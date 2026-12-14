# Ankirec

A small command-line tool for making Anki sentence cards while you watch or listen to something.

## Overview

Ankirec records a short clip of your screen and audio, generates TTS for the target word, and sends the result to Anki as a note. It's meant for language learners who make cards from immersion material (videos, games, podcasts, etc.).

Features:

- Screenshot and audio clip captured automatically for each card
- TTS audio for the target word
- Today's date and the current source (what you're watching or reading) filled in for you
- Works with any Anki note type – you map your fields in the config
- A tree of sources (folders and items), optionally synced between devices
- Linux and Windows

## Getting started

### Prerequisites

- Python 3.10+
- ffmpeg on your path (check with `ffmpeg -version`)
- Anki with the [AnkiConnect](https://ankiweb.net/shared/info/2055492159) add-on (Anki needs to be open when sending notes)
- Optional: an account for syncing sources – see [Syncing sources](#syncing-sources)

On Linux you'll also need `pulseaudio-utils`:

```bash
sudo apt install pulseaudio-utils
```

### Installation

Installing with [pipx](https://pipx.pypa.io/) is recommended.

```bash
git clone https://github.com/pickled-pear/ankirec.git
cd ankirec

# Linux
pipx install --editable ".[linux]"

# Windows
pipx install --editable ".[windows]"

ankirec --help
```

### Setup

Open the config to set it up:

```bash
# open the config file in your text editor
ankirec config open

# or view the current settings
ankirec config list
```

The main settings to change are:

- `deckname` – the Anki deck to send notes to
- `cardmodel` – the note type to use (in Anki: Tools → Manage Note Types, or Ctrl+Shift+N)
- `cardmodel_fields` – the fields of that note type

These are case sensitive and must match Anki exactly.

To give a field special behaviour, add a flag after its name with a colon:

    "cardmodel_fields": ["Picture:image", "Clip:sentenceaudio", "Expression:word", "ExpressionAudio:wordaudio", "Meaning", "Notes:optional"]

| Flag | Required | Unique | Effect |
| :---: | :---: | :---: | :--- |
| `image`, `screenshot` | Yes (for now) | Yes | Inserts the screenshot |
| `sentenceaudio` | Yes | Yes | Inserts the recorded audio |
| `word`, `term` | No | Yes | Generates TTS from this field |
| `wordaudio` | Yes, if `word` is used | Yes | Holds the generated TTS |
| `date` | No | Yes | Inserts today's date |
| `source` | No | Yes | Inserts the active source |
| `optional` | No | No | Lets a manual field be left blank |

Flags aren't case sensitive, and spaces, underscores and hyphens are ignored, so `:wordaudio`, `:WordAudio` and `:word_audio` are all the same.

If a field's name already matches a flag (e.g. `Image` or `Word Audio`), the flag is applied automatically.

Fields without a flag are filled in by you when you make a card. Add `:optional` to allow one to be left blank.

## Usage

`--help` on any command covers most of what you need. A typical session looks like this:

1. Set the source you're about to watch or read (`ankirec source set`)
2. Start recording (`ankirec record`) and make cards as you go
3. Send the saved notes to Anki (`ankirec notes send`) – this can happen automatically if configured

### Recording

```bash
ankirec record

# with extra output
ankirec record --verbose

# stop with Ctrl+C
```

Notes are saved locally to `notes.json` first, so they're kept even if Anki isn't open.

### Sending notes to Anki

With Anki open and AnkiConnect installed:

```bash
ankirec notes send
```

### Sources

A source is whatever you're learning from – a show, a book, a channel. Sources are kept in a tree of folders, and the active one is inserted into any field flagged `source`.

```bash
ankirec source --help
```

### Syncing sources

You can sync your sources tree between devices with an online account.

```bash
# create an account (you'll be asked for a password)
ankirec source sync signup you@example.com

# verify your email, then log in
ankirec source sync login you@example.com

# turn syncing on or off
ankirec source sync toggle

# upload local sources, replacing the online copy
ankirec source sync push --confirm

# download online sources, replacing the local copy
ankirec source sync pull --confirm

# log out on this device
ankirec source sync logout
```

`push` and `pull` replace the other side rather than merging, so check which direction you want first.

### Configuration

```bash
# show all settings
ankirec config list

# show one setting
ankirec config list --key deckname
ankirec config list --key anki.deckname

# change a setting
ankirec config set deckname mydeck

# use section.key if a name is ambiguous
ankirec config set anki.deckname mydeck

# pass several values (or a [bracketed, list]) to store a list
ankirec config set cardmodel_fields "Picture:image" "Clip:sentenceaudio" "Expression:word" "ExpressionAudio:wordaudio" "Meaning"

# open the config file in your text editor
ankirec config open

# add any new default settings after updating
ankirec config update

# reset to defaults
ankirec config reset --confirm
```

Other settings you might want to change:

| Setting | Default | Effect |
| :--- | :---: | :--- |
| `anki.ankiconnect_port` | `8765` | AnkiConnect's port. Only change this if you changed it in AnkiConnect |
| `anki.ankiconnect_api_ver` | `6` | AnkiConnect API version |
| `anki.tts_voices` | `[]` | TTS voices to choose from, e.g. `af-ZA-AdriNeural` ([full list](https://gist.github.com/BettyJJ/17cbaa1de96235a7f5773b8690a20462)) |
| `anki.anki_profile` | `User1` | Your Anki profile name (File → Switch Profile in Anki) |
| `recording.recording_volume_lufs` | `-23` | Target loudness for recorded audio. Something below -18 works well |
| `recording.blocksize` | `4096` | Audio buffer size. Increase it on slower machines |
| `recording.image_compression_factor` | `5` | Screenshot compression. 2 is barely noticeable, 10 is quite noticeable |

## Project structure

```
ankirec/
├── src/              # Source code
└── README.md
```

## Development

Install in editable mode (see [Installation](#installation)) so changes take effect without reinstalling.

Commands use [Click](https://click.palletsprojects.com/). To add a command group, create a file in `cli/commands/` and register it in `cli/cli.py` with `cli.add_command(...)`.

### Contributing

This is a small personal project, so I may not get round to reviewing pull requests. Issues are welcome.

## Troubleshooting

**`Bad working directory: ...`**
Ankirec won't run from system folders (e.g. `C:\Windows`, `/usr`, `/etc`) or the root of a drive. Run it from a normal folder, such as your home directory.

**Sending notes fails or can't connect**
Check that Anki is open and AnkiConnect is installed. If you changed AnkiConnect's port, set `anki.ankiconnect_port` to match.

**Anki says the deck, note type or a field doesn't exist**
`deckname`, `cardmodel` and each name in `cardmodel_fields` must match Anki exactly, including capitals and spaces.

**Recording fails, or there's no audio**
Check ffmpeg is on your path with `ffmpeg -version`. On Linux, make sure `pulseaudio-utils` is installed.

**`Not signed in. Sign in first`**
Run `ankirec source sync login YOUR_EMAIL`. If you've just signed up, verify your email first.

**Settings are missing after updating**
Run `ankirec config update` to add new default settings to your config.

## Author

[pickled-pear](https://github.com/pickled-pear)

## Support

For issues or questions, open an [issue](https://github.com/pickled-pear/ankirec/issues).
