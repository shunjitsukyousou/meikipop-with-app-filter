# meikipop - universal japanese ocr popup dictionary

instantly look up japanese words anywhere on your screen. meikipop uses optical character recognition (ocr) to read text from websites, games, scanned manga, or even hard-coded video subtitles, giving you effortless dictionary lookups with the press of a key (or even without)!

https://github.com/user-attachments/assets/a1834197-3059-438c-a2dc-716e8ec9078f



## features

*   **works everywhere:** if you can see it on your screen, you can look it up. no more limitations of browser extensions, hooks or application-specific tools.
*   **ocr-powered:** reads japanese text directly from images, making it perfect for games, comics, and videos.
*   **blazingly fast:** the dictionary is pre-processed into a highly optimized format for instant lookups. the ui is designed to be lightweight and responsive.
*   **simple & intuitive:** just point your mouse and press a hotkey. that's it.
*   **highly customizable:** change the hotkey, theme, colors, and layout to create your perfect reading experience.
*   **region or fullscreen:** scan your entire screen or select a specific region (like a game window or manga page) to improve performance.
*   **pluggable ocr backend:** lets you choose whatever ocr suits you best. whether you want the highest accuracy remote ocr, that runs great even on low-end hardware or you want blazingly fast and private local ocr.

## philosophy & limitations

meikipop is designed to do one thing and do it exceptionally well: provide fast, frictionless, on-screen dictionary lookups.

it is heavily inspired by the philosophy of [Nazeka](https://github.com/wareya/nazeka), a fantastic browser-based popup dictionary, and aims to bring that seamless experience to the entire desktop. it also draws inspiration from the ocr architecture of [owocr](https://github.com/AuroraWright/owocr/tree/master/owocr).

to maintain this focus, there is one thing meikipop is **not**:

*   **it is not a multi-dictionary tool.** while meikipops lets you import yomitan dictionaries, it is designed to run best with a single, semi-custom jmdict+kanjidic dictionary. 

## installation

there are a few different ways to install and run meikipop. note that when meikipop is started for the first time, a dictionary and ocr models may be downloaded.

### easiest: prepackaged binaries

just download, unpack and start the executable binary. no python installation required:
* https://github.com/rtr46/meikipop/releases/latest

### recommended: install via pypi

if you already have python 3.10+ installed, this is the most flexible option that lets you run directly from source, enables you to edit the program and lets you add your own custom ocr providers. 

```bash
#... activate your environment if any
pip install --upgrade meikipop
meikipop  # run the application
```

### for development: editable install

if you are planning to modify, fork or contribute to meikipop, it is best to checkout this repo and create an editable install

```bash
#... activate your environment if any
git clone https://github.com/rtr46/meikipop.git
cd meikipop
pip install -e .
meikipop  # run the application
```

### platform support

* **windows, linux (x11)** - these are the primary supported platforms
* **macos** - supported thanks to community contributions
* **linux (wayland)** - it can work in principle thanks to community contributions, but may require additional trouble shooting

see for platform specific setup details:
<details>
<summary>macos</summary>

* go to **System Preferences** > **Security & Privacy** > **Privacy**
* add/enable your terminal app in **Input Monitoring**, **Screen Recording** and **Accessibility**

note that there may be problems when using python 3.14. use one of [these workarounds](https://github.com/rtr46/meikipop/issues/43) if necessary.
</details>

<details>
<summary>wayland (alpha)</summary>

it is possible to run meikipop on wayland in principle, but depending on your specific setup you may need to take additional steps like installing additional dependencies, fixing some of the wayland specific code or changing some of your setup. since the wayland eco system is terribly fragmented and deliberately prevents apps like meikipop from working natively, don't expect any support, but feel free to open an issue regardless.

here are some tips and recommendations:
* consider switching to x11
* the easiest and most compatible way is trying to run the flatpak distribution of meikipop first, before trying any of the other tips 
* if the flatpak does not work for you, install via pypi or create an editable install and avoid the linux prebuilt, which only got tested on x11
* make sure you have xwayland working
* you may need to install additional python dependencies, depending on your system like `pip install pygobject`
* you may need to install additional os dependencies, depending on your distribution like:
  * fedora: `sudo dnf install libxcb xcb-util xcb-util-cursor libxkbcommon-x11 libxkbcommon xcb-util-wm xcb-util-keysyms pipewire-gstreamer`
  * ubuntu: `sudo apt install cmake libcairo2-dev libgirepository-2.0-dev libgstreamer1.0-dev gstreamer1.0-pipewire libxcb-xkb-dev libxcb-cursor-dev libxcb-xinerama0 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1-dev libxcb-shape0`
* if meikipop is running, but doesn't show any popups, make sure to test lookups on a windowed xwayland application like steam
* ask your favorite llm for help
</details>

## how to use

1.  run the application (`meikipop`).
2.  the first time you run the app in `region` mode, you will be prompted to select an area of your screen to scan.
3.  move your mouse over any japanese text on your screen.
4.  a popup with dictionary entries will appear.
5.  **right-click the system tray icon** to open the settings, reselect the scan region, change the ocr provider or quit the application.

## configuration

you can fully customize meikipop's behavior and appearance. right-click the tray icon and choose "settings" to open the configuration gui.

changes are saved to a platform-specific user data directory which contains `config.ini` and the `dictionaries` folder:
- windows: `%LOCALAPPDATA%\meikipop\`
- linux: `~/.config/meikipop/`
- macos: `~/Library/Application Support/meikipop/`

meikipop opens a [texthooker page](https://anacreondjt.gitlab.io/texthooker.html) in your browser when it starts. turn it off with *settings → general → open texthooker page on start*, or set another address as `texthooker_url` in `config.ini`.

## using alternative ocr backends...

meikipop's architecture allows you to choose whatever ocr suits your use case best:
- meikiocr (default/local): possibly the fastest local ocr worth using on cpu and can run even faster on nvidia gpus. primarily designed for video games with horizontal text. poor accuracy for vertical text.
- google lens (remote): high accuracy, but requires an internet connection and has higher latency then the local options.
- chrome screen ai (local): alternative local ocr worth checking out if meikiocr does not fit your use case. requires additional setup ([instructions](https://github.com/rtr46/meikipop/releases/tag/v1.10.0))
- owocr: owocr lets you choose from even more ocr backends (see below)
- custom ocr provider: if you are running from source it is very simple to integrate any ocr provider on your own (see below) 

### ...via owocr provider

owocr lets you run any relevant ocr engine and lets meikipop use it. just run a local [owocr](https://github.com/AuroraWright/owocr/tree/master/owocr) instance and select the owocr ocr provider from meikipop's system tray menu.

make sure you:

* use owocr 1.15.0 or newer
* enable reading from and writing to websockets
* choose the json output format
* and use an ocr backend that supports coordinates (most do)
    ```bash
    pip install -U "owocr>=1.15"
    owocr -r websocket -w websocket -of json -e glens # replace glens with your favorite owocr backend
    ```

### ...via custom ocr provider

you can develop your own ocr provider. to get started, you can copy the `dummy` provider and use it as a template.

for a complete guide, see: [how to create a custom ocr provider](docs/CUSTOM_OCR_PROVIDER.md)

## tests

```bash
pip install pytest
pytest
```

## building your own dictionary (optional)

in case you want to update your dictionary you can simply run:

```bash
meikipop build-dict
```

## languages & dictionaries

meikipop can look up **japanese** or **simplified chinese**. switch between them under *settings → language & dictionaries*, from the tray icon's *language* menu, or with the language hotkey (default `ctrl+alt+l` on windows; change it under *settings → hotkeys*). japanese uses the bundled jmdict+kanjidic dictionary; chinese needs a yomitan dictionary you import yourself (e.g. a cc-cedict yomitan zip). for chinese, google lens ocr is recommended, since meikiocr is trained on japanese.

the *language & dictionaries* tab lets you import yomitan `.zip` files, enable/disable, reorder and remove them. each import is stored as its own dictionary and **never overwrites the default dictionary**. dictionaries are sqlite databases, so meikipop reads only the words that you look up and starts quickly. large dictionaries are imported on several cpu cores (half of them, up to 4; change it with *cpu cores for importing*). dictionaries of older versions are converted once, at the first start. if an older version of meikipop did overwrite it, use *re-download default*.

click *recommended…* there to download dictionaries that work well with meikipop: kotonohate words and kanji, bee's ultimate grammar dictionary, the jiten frequency list and cc-cedict (chinese). each file is checked before the import. frequency dictionaries also sort the results, and kanji dictionaries replace the meanings in the kanji entry. while kotonohate words is enabled, the default dictionary keeps only the entries that kotonohate does not have. without kotonohate, meikipop downloads the complete one again.

## reading text from games (windows)

meikipop can look up the exact text of a game with [LunaHook](https://github.com/HIllya51/LunaTranslator) (gpl-3.0). ocr still finds the word under your mouse, and is used whenever no hooked text fits.

1. *settings → games → download* gets one fixed luna translator release, checks its sha-256 and keeps only the hook files. *choose folder* uses a luna translator 12 that you already have.
2. start a game and press `ctrl+alt+h` (or tray → *game → hook*). read two lines with the mouse over the text, and meikipop finds the right text by itself. from then on it hooks the game when it starts.
3. wrong text? tray → *game → wrong text?* shows everything the game sends and lets you choose.

hooking puts a dll into the game. **never do this with online games that have anti-cheat**: set them to *ocr only*. meikipop refuses the ones it recognizes, but it does not know all of them. the hook runs in its own process, so a crash there does not close meikipop.

**character counter:** counts the kana and kanji that you read in these games, without repeated, backlog and skipped lines. for games without a hook, draw a box around the text once (tray → *game → draw text box*).

**nihongotracker:** *settings → games → send to nihongotracker* adds the characters and the number of lookups to the open play session on the same computer. a word counts once per line, when its popup stays open for half a second. the words are never sent, and a log is never created.

## frequent words

*settings → frequent words* can remember the words you look up, with the number of days and the last sentence. it is off by default and stays on your computer.

## anki cards

press **shift+alt+a** while the popup shows a word, or up to ten seconds after it closed, to make an anki card of it. the card can have the word, its reading, the definition, the sentence, the frequency and the audio.

1. install the [ankiconnect](https://ankiweb.net/shared/info/2055492159) add-on and keep anki open.
2. under *settings → anki*, choose a deck and a note type, and check what goes into each field. japanese and chinese have their own settings.
3. change the keys under *settings → hotkeys*. on linux and macos the hotkey is off until you set one.

the audio comes from the source of *settings → audio*. the system voice can't make files, so cards use kokoro instead. if kokoro is not available, japanese words use the japanesepod101 recording, which sends the word to that site. without either, the card is made without audio and a notification says why.

## word audio

meikipop can say the word in the popup out loud. under *settings → audio* (or the tray's *word audio* menu) choose **automatic** (plays when the popup settles on a word), **only with audio hotkey**, or **off**.

audio sources:
* **kokoro ai voice (default)** — [kokoro-82m](https://huggingface.co/hexgrad/Kokoro-82M) running locally on the cpu, japanese and chinese, no internet needed after setup. click *download* in the audio tab (about 350 mb, once) or *choose folder* to reuse an existing sherpa-onnx `kokoro-multi-lang-v1_0` folder. japanese is read from the dictionary reading using misaki's kana phoneme table.
* **system voice** — your operating system's text-to-speech voices (requires a japanese/chinese voice to be installed).
* **japanesepod101** — native recordings for japanese (needs internet, cached locally); words without a recording use kokoro.

imports also work from the command line (they are added to the same library):

```bash
# try to keep as much of the dictionary's original formatting
meikipop import-yomitan-dict-html my_yomitan_dict.zip
# or create a compact, text only dictionary
meikipop import-yomitan-dict-text my_yomitan_dict.zip
# language is auto-detected; override it if needed
meikipop import-yomitan-dict-html cedict.zip --language chinese
# write a standalone pickle instead of adding to the library
meikipop import-yomitan-dict-text dict1.zip dict2.zip -o merged.pkl
```

## license

meikipop is licensed under the GNU General Public License v3.0. see the `LICENSE` file for the full license text.


