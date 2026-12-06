# Lizenzen

Erzeugt aus `docs/third-party.json` mit `python3 .github/blueprint/third_party.py --lizenzen` – nicht von Hand bearbeiten. Die Spalte «Vermarkten» sagt, ob ein vermarktetes bzw. kostenpflichtiges Angebot die Komponente so einsetzen darf (ja, nein, prüfen).

## TagStudioSX selbst

| Komponente | Verwendung | Lizenz | Vermarkten |
|---|---|---|---|
| [TagStudioSX](https://github.com/MarkusKeller8200/markussxch-tagstudio) | Dieses Programm | GPL-3.0-or-later | ❔ offen |

## Im Programm enthalten (Installer)

| Komponente | Verwendung | Lizenz | Vermarkten |
|---|---|---|---|
| [Python (CPython)](https://www.python.org) | Laufzeitumgebung, im Installer enthalten | PSF-2.0 | ❔ offen |
| [pywebview](https://github.com/r0x0r/pywebview) | App-Fenster für die Oberfläche | BSD-3-Clause | ❔ offen |
| [pythonnet](https://github.com/pythonnet/pythonnet) | Von pywebview unter Windows genutzt (WebView2-Anbindung) | MIT | ❔ offen |
| [clr_loader](https://github.com/pythonnet/clr-loader) | Von pythonnet genutzt (Windows) | MIT | ❔ offen |
| [proxy_tools](https://pypi.org/project/proxy-tools/) | Von pywebview genutzt | MIT | ❔ offen |
| [Bottle](https://bottlepy.org) | Von pywebview genutzt (lokaler Webserver im Browser-Modus) | MIT | ❔ offen |
| [typing_extensions](https://github.com/python/typing_extensions) | Von pywebview genutzt | PSF-2.0 | ❔ offen |
| [PyObjC](https://github.com/ronaldoussoren/pyobjc) | Von pywebview unter macOS genutzt | MIT | ❔ offen |
| [Pillow](https://python-pillow.org) | Cover-Vorschaubilder (optional, im Installer enthalten) | MIT-CMU | ❔ offen |
| [uv](https://github.com/astral-sh/uv) | Legt die Python-Umgebungen der Plugins an (Programmdatei im Installer) | MIT OR Apache-2.0 | ❔ offen |
| [PyInstaller (Bootloader)](https://pyinstaller.org) | Baut die App; der Startteil (Bootloader) ist im Programm enthalten | GPL-2.0-or-later mit Bootloader-Ausnahme | ❔ offen |
| [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/) | Anzeige der Oberfläche unter Windows (Bestandteil von Windows, nicht mitgeliefert) | Microsoft-Software-Lizenzbedingungen | ❔ offen |

## Von Plugins bei Bedarf installiert

| Komponente | Verwendung | Lizenz | Vermarkten |
|---|---|---|---|
| [python-build-standalone](https://github.com/astral-sh/python-build-standalone) | Eigenes Python für Plugin-Umgebungen (z. B. Stems mit Python 3.12), von uv geladen | MPL-2.0 | ❔ offen |
| [python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator) | Plugin Stems: Trennung in Spuren | MIT | ❔ offen |
| [PyTorch](https://pytorch.org) | Plugin Stems und Tonart (OpenKeyScan): Rechenbibliothek der Modelle | BSD-3-Clause (enthält Teile unter Apache-2.0, MIT, BSD-2-Clause, BSL-1.0, ISC, Zlib) | ❔ offen |
| [ONNX Runtime](https://onnxruntime.ai) | Plugin Stems: Ausführung von ONNX-Modellen (CPU, DirectML, CUDA) | MIT | ❔ offen |
| [librosa](https://librosa.org) | Plugin Stems und Tonart (OpenKeyScan): Audio laden, CQT-Spektrogramm | ISC | ❔ offen |
| [audioread](https://github.com/beetbox/audioread) | Plugin Stems: Audio-Dateien lesen | MIT | ❔ offen |
| [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) | Plugin Stems, Lautheit und Mix analysieren: liefert eine FFmpeg-Programmdatei | BSD-2-Clause | ❔ offen |
| [NumPy](https://numpy.org) | Plugin Mix analysieren: Spektrogramm und Fingerabdrücke | BSD-3-Clause | ❔ offen |
| [SciPy](https://scipy.org) | Plugin Mix analysieren: Spitzen im Spektrogramm finden | BSD-3-Clause | ❔ offen |
| [FFmpeg](https://ffmpeg.org) | Plugin Stems (MP3 schreiben) und Lautheit (Messung, angeglichene Kopie) | LGPL-2.1-or-later bzw. GPL (je nach Build) | ❔ offen |
| [Trennmodelle (Demucs, MDX, RoFormer …)](https://github.com/nomadkaraoke/python-audio-separator#supported-models) | Plugin Stems: werden beim ersten Gebrauch geladen | je Modell verschieden (z. B. Demucs: MIT) | ❔ offen |
| [OpenKeyScan Analyzer (Netz model.py und Modell openkeyscan3.pt)](https://github.com/rekordcloud/openkeyscan-analyzer) | Plugin Tonart (OpenKeyScan): Tonart-Erkennung; beim Installieren von Commit d5cac64 geladen und per SHA-256 geprüft, nicht mitgeliefert | MIT (Code); Modell trainiert mit GiantSteps-Datensätzen (CC BY-SA 4.0) | ❔ offen |
| [GiantSteps Key / GiantSteps MTG Key](https://github.com/GiantSteps/giantsteps-mtg-key-dataset) | Trainingsdaten des OpenKeyScan-Modells (nicht in TagStudioSX enthalten) | CC BY-SA 4.0 | ❔ offen |
| [PyAV](https://github.com/PyAV-Org/PyAV) | Plugin Tonart (OpenKeyScan): MP3/M4A dekodieren (enthält FFmpeg-Bibliotheken) | BSD-3-Clause | ❔ offen |

## Externe Programme (vom Benutzer installiert)

| Komponente | Verwendung | Lizenz | Vermarkten |
|---|---|---|---|
| [Chromaprint (fpcalc)](https://acoustid.org/chromaprint) | Plugin Online-Metadaten: Fingerabdruck für AcoustID (optional) | LGPL-2.1-or-later (fpcalc-Build teils MIT/LGPL) | ❔ offen |
| [OpenKeyScan (Desktop-App)](https://www.openkeyscan.com) | Plugin OpenKeyScan-App: Tonart über die lokale API (optional, vom Benutzer installiert) | Nutzungsbedingungen von Rekordcloud (kostenlos) | ❔ offen |

## Online-Dienste (nur mit Plugins, eigener Zugang)

| Komponente | Verwendung | Lizenz | Vermarkten |
|---|---|---|---|
| [MusicBrainz / Cover Art Archive](https://musicbrainz.org) | Plugin Online-Metadaten | Daten: CC0 (Kerndaten), teils CC BY-NC-SA 3.0; Cover: Rechte der Inhaber | ❔ offen |
| [AcoustID](https://acoustid.org) | Plugin Online-Metadaten: Erkennung per Fingerabdruck (eigener Schlüssel) | Nutzungsbedingungen des Dienstes | ❔ offen |
| [Deezer API](https://developers.deezer.com) | Plugin Online-Metadaten, Entdecken | Nutzungsbedingungen von Deezer | ❔ offen |
| [iTunes Search API](https://performance-partners.apple.com/search-api) | Plugin Online-Metadaten | Nutzungsbedingungen von Apple | ❔ offen |
| [Microsoft Graph (OneDrive)](https://learn.microsoft.com/graph/api/resources/onedrive) | Plugin OneDrive (Abgleich über die Dienste, eigene App) | Microsoft APIs Terms of Use | ❔ offen |
| [Google Drive API](https://developers.google.com/workspace/drive/api) | Plugin Google Drive (Abgleich über die Dienste, eigene App) | Google APIs Terms of Service | ❔ offen |
| [Dropbox API](https://www.dropbox.com/developers/documentation) | Plugin Dropbox (Abgleich über die Dienste, eigene App) | Dropbox API Terms and Conditions | ❔ offen |
| [SonoVault API](https://sonovault.now/docs) | Plugin SonoVault (eigener Schlüssel, Online-Metadaten, Plattform-IDs) | SonoVault Terms of Service | ❔ offen |
| [Discogs API](https://www.discogs.com/developers) | Plugin Online-Metadaten (eigenes Token) | Discogs API Terms of Use | ❔ offen |
| [Last.fm API](https://www.last.fm/api) | Plugin Online-Metadaten (eigener Schlüssel) | Last.fm API Terms of Service | ❔ offen |
| [LRCLIB](https://lrclib.net) | Plugin Liedtexte (frei, ohne Schlüssel) | Nutzungsbedingungen des Dienstes; Liedtexte: Rechte der Urheber | ❔ offen |
| [Beatport API v4 (inoffiziell)](https://www.beatport.com) | Plugin Beatport und Entdecken – mit dem eigenen Beatport-Konto | Nutzungsbedingungen von Beatport | ❔ offen |
| [Lexicon Local API](https://www.lexicondj.com) | Plugin Lexicon: liest Werte aus dem lokal laufenden Lexicon | Nutzungsbedingungen von Lexicon | ❔ offen |
| [Spotify Web API](https://developer.spotify.com/documentation/web-api) | Plugin Spotify: Playlists, Titel-Daten, gefolgte Künstler – mit eigener Spotify-App, nur lesen | Spotify Developer Terms | ❔ offen |
| [SoundCloud API](https://developers.soundcloud.com/docs/api) | Plugin SoundCloud: Playlists, Likes, Titel-Daten, gefolgte Konten – mit eigener SoundCloud-App, nur lesen | API-Nutzungsbedingungen von SoundCloud | ❔ offen |

## Vorlagen, Formatbeschreibungen und Texte (kein fremder Code übernommen, ausser wo vermerkt)

| Komponente | Verwendung | Lizenz | Vermarkten |
|---|---|---|---|
| [serato-tags (Jan Holthuis)](https://github.com/Holzhaus/serato-tags) | Formatbeschreibung der Serato-Felder (Cues, Loops, Beatgrid) – eigene Umsetzung in serato.py/cues.py | MIT | ❔ offen |
| [beets-beatport4](https://github.com/Samik081/beets-beatport4) | Vorbild für den Anmeldeablauf an der Beatport-API – eigene Umsetzung im Beatport-Plugin | MIT | ❔ offen |
| [harmonic-flow](https://github.com/roneni/harmonic-flow) | Idee für die DJ-Set-Optimierung – kein Code übernommen (Projekt ohne Lizenz) | keine Lizenz angegeben – nur Idee | ❔ offen |
| [ID3v2.3 / ID3v2.4](https://id3.org) | Spezifikation des Tag-Formats – eigene Umsetzung in id3tags.py | frei verfügbare Spezifikation | ❔ offen |
| [EBU R 128](https://tech.ebu.ch/publications/r128) | Lautheitsmessung im Plugin Lautheit (Messung durch FFmpeg) | EBU-Empfehlung (frei verfügbar) | ❔ offen |
| [Lucide Icons](https://lucide.dev) | Stil-Vorbild der Symbole; einzelne Symbole daran angelehnt | ISC | ❔ offen |
| [Contributor Covenant 2.1](https://www.contributor-covenant.org) | Vorlage für CODE_OF_CONDUCT.md (übersetzt) | CC BY 4.0 | ❔ offen |
| [GNU General Public License v3](https://www.gnu.org/licenses/gpl-3.0.html) | Lizenztext in LICENSE | unveränderte Weitergabe erlaubt | ❔ offen |

## Bau, Tests und Entwicklung (nicht im Programm enthalten)

| Komponente | Verwendung | Lizenz | Vermarkten |
|---|---|---|---|
| [Inno Setup](https://jrsoftware.org/isinfo.php) | Baut den Windows-Installer | Inno Setup License (frei) | ❔ offen |
| [Playwright (Python)](https://playwright.dev/python/) | Oberflächen-Tests | Apache-2.0 | ❔ offen |
| [actions/checkout](https://github.com/actions/checkout) | Workflows: Quellcode holen | MIT | ❔ offen |
| [actions/setup-python](https://github.com/actions/setup-python) | Workflows: Python einrichten | MIT | ❔ offen |
| [actions/upload-artifact](https://github.com/actions/upload-artifact) | Workflows: Bauergebnisse ablegen | MIT | ❔ offen |
| [actions/download-artifact](https://github.com/actions/download-artifact) | Workflows: Bauergebnisse holen | MIT | ❔ offen |
| [github/codeql-action](https://github.com/github/codeql-action) | Workflow CodeQL: Sicherheitsprüfung | MIT | ❔ offen |

**Noch zu klären (Vermarkten):** Python (CPython), pywebview, pythonnet, clr_loader, proxy_tools, Bottle, typing_extensions, PyObjC, Pillow, uv, python-build-standalone, PyInstaller (Bootloader), Microsoft Edge WebView2 Runtime, python-audio-separator, PyTorch, ONNX Runtime, librosa, audioread, imageio-ffmpeg, NumPy, SciPy, FFmpeg, Trennmodelle (Demucs, MDX, RoFormer …), OpenKeyScan Analyzer (Netz model.py und Modell openkeyscan3.pt), GiantSteps Key / GiantSteps MTG Key, PyAV, Chromaprint (fpcalc), OpenKeyScan (Desktop-App), Inno Setup, MusicBrainz / Cover Art Archive, AcoustID, Deezer API, iTunes Search API, Microsoft Graph (OneDrive), Google Drive API, Dropbox API, SonoVault API, Discogs API, Last.fm API, LRCLIB, Beatport API v4 (inoffiziell), Lexicon Local API, Spotify Web API, SoundCloud API, serato-tags (Jan Holthuis), beets-beatport4, harmonic-flow, ID3v2.3 / ID3v2.4, EBU R 128, Lucide Icons, Contributor Covenant 2.1, GNU General Public License v3, Playwright (Python), actions/checkout, actions/setup-python, actions/upload-artifact, actions/download-artifact, github/codeql-action
