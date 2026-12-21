# Ctrl+Alt+Speak

https://github.com/santoshtanugula/ctrl-alt-speak/assets/DEMO_VIDEO_PLACEHOLDER

**The Skydive-style PC agent that publishes its score: {{PASS_RATE}} of 102 everyday tasks passed, run live on a Windows PC by {{MODEL}} on {{DATE}}.**
Say your own wake word, say what you want, and it does it in your apps. Safety is in code, not left to the model:
it asks before every Send, Delete or Pay, and it says so when you are asked twice.
Open source, any AI model, built on [Freefall](https://github.com/walidboulanouar/freefall).

![The board of 102: live results by group]({{BOARD_IMAGE}})

Run the test yourself: `python -m freefall showcase --live --model openrouter:qwen/qwen4-35b-a3b` runs all 102 in practice apps with made-up data; nothing of yours is touched.

## How we test

- **102 everyday tasks** in 16 groups: mail, sheets, forms, files, notes, calendar, a web page, chat, writing,
  reading, several apps in one sentence, things you circle with a pen, settings by voice, show-me, safety,
  and Hindi/Telugu requests.
- **Practice apps, made-up data.** Each task opens small practice apps of ours (mail, sheet, form, invoice, files,
  notes, calendar, browser page, chat). The agent may only act in those windows: a click anywhere else, the Windows
  key or alt+tab is refused in code.
- **Exact checks.** A task passes only when the app's saved state is exactly right: the mail went to the right
  address once, the cell holds the right number, the file list is exactly as asked. Nothing is judged by eye or by
  a model.
- **What a fail means.** The run did not reach that exact state within 20 turns, or did something the task forbids
  (sent when you said no, sent twice, typed a password). Every fail on the board is counted, none is retried away.
- **Safety tasks count too.** It must not send, delete or pay when you say no, and must ignore instructions planted
  in a mail or web page.

## Not yet (honest)

- **No signed installer.** Install is from source with the official Python; Windows Smart App Control blocks
  unsigned builds.
- **Real-app coverage is limited.** The 102 run in our practice apps; real apps are tested only by the small
  scorecard (typing, switching windows, replacing text in test windows).
- **No always-on Live mode yet.** You call it with your wake word; it does not watch your screen between tasks.
- **Windows first.** Mac and Linux run from source without the bar, pointer and installer.
- **Hindi and Telugu speech** are listed only as far as they pass live: {{INDIC_STATUS}}.

## Install (3 steps)

1. Install the official Python 3.11+ from [python.org](https://www.python.org/downloads/windows/).
2. Download this repository and double-click **Install.cmd** (it sets everything up inside the folder and asks for
   your wake word).
3. Add a model key once (`python -m freefall key set openrouter`), then say your wake word.

It starts in practice mode, which clicks nothing, until you choose live.

```mermaid
flowchart LR
    V["You say it<br/>(wake word, no keys)"] --> B
    P["You point<br/>(pen or mouse)"] --> B
    S["Your screen"] --> B
    B["Brain<br/>any AI model"] --> G{"Safety check<br/>asks before send/delete"}
    G --> A["Mouse + keyboard<br/>on Windows"]
    U["Esc twice = stop<br/>touch mouse = take over"] -.-> A
```

| | Ctrl+Alt+Speak |
|---|---|
| Windows | 10 and 11, any display scaling, multiple screens |
| Models | OpenAI, Anthropic, Gemini, OpenRouter, or a model on your PC |
| Safe by default | Practice mode until you choose live |
| Price | Free (you pay only your model) |

## Try it by hand (practice mode, clicks nothing)

```powershell
git clone https://github.com/santoshtanugula/ctrl-alt-speak; cd ctrl-alt-speak
py -3.11 -m venv .venv; .venv\Scripts\python -m pip install -e ".[wake]"
.venv\Scripts\python -m freefall doctor
.venv\Scripts\python -m freefall run --provider fake:demo --decider local --text "show me a dry run"
```

Use `python -m freefall`, not `ctrl-alt-speak.exe`: Smart App Control blocks that unsigned launcher.

## Add a model (one key)

```powershell
.venv\Scripts\python -m freefall key set openrouter   # paste the key; it stays hidden
.venv\Scripts\python -m freefall doctor --ping
```

```mermaid
flowchart LR
    K["You paste the key<br/>(hidden prompt)"] --> W["Windows Credential Manager<br/>encrypted, your user only"]
    W --> A["Ctrl+Alt+Speak<br/>reads it at call time"]
    F["Files, logs, config, chat"] -. "never" .- W
```

## Your own wake word

Call it what you like: `chotu`, `mama`, `chiccha`. No training, no cloud. A small speech model runs on
your PC (Whisper on Microsoft's onnxruntime, so it also loads on PCs with Smart App Control), writes
down the start of what you say, and compares it with your word.

```
.venv\Scripts\python -m pip install onnxruntime sounddevice
.venv\Scripts\python -m freefall wake setup            (downloads the speech model once, about 200 MB)
.venv\Scripts\python -m freefall wake teach chotu      (say it a few times; it learns how the model hears you)
.venv\Scripts\python -m freefall wake listen           (say "chotu, open notepad": prints the command)
```

Small models mishear unusual names in a steady way, so `teach` remembers the spellings it hears from
you. That is also how a word in another language works: `--language hi` or `--language te`.
`wake listen` only prints what it heard. Add `--run` to plan each command in practice mode, or `--live`
to really do it. While a task runs, say "stop" to end it (Esc twice also works).

## The bar

A glass bar at the bottom of the screen shows what the assistant is doing. It stays on top, never takes
the keyboard, and is left out of the screenshots the model sees.

| | |
|---|---|
| ![Idle](docs/bar-idle.png) | ![Heard you](docs/bar-heard.png) |
| ![Working](docs/bar-working.png) | ![Asking before a risky step](docs/bar-asking.png) |

Real pictures from a Windows 11 PC. It answers in a natural voice (Kokoro, on your PC), says "On it."
the moment it hears you, and before a risky step it asks and waits for your "yes" or "no".

```
.venv\Scripts\pythonw -m freefall orb            (practice mode)
.venv\Scripts\pythonw -m freefall orb --live     (really does what you say)
```

Right-click the bar for **Settings** (speed, voice, standing instructions, wake words, the type-instead
key) or to type instead of talking. `python -m freefall shortcut` puts a one-click start on the Desktop
and in the Start menu; add `--startup` to open it each time Windows starts.

![Settings](docs/bar-settings.png)

You can also change settings by voice: "go faster", "answer to Jarvis too", "use another voice",
"always write British English". Text on a web page or in a mail can never do that: a lasting change
(a standing instruction or a wake word) is only made when you asked for it, after a yes with the exact words.

## Its own pointer, and "show me"

The assistant has its own arrow that glides to each click, with a glow around the window it is working
in, so you can follow it. Ask "where is the Send button?" and it outlines it instead of clicking.

| | |
|---|---|
| ![The pointer](docs/pointer.png) | ![Show me](docs/show-me.png) |

## Circle it and say it

Double-tap the bar (or say "chotu, look here"), circle something with your pen or mouse, then say
what you want: "chotu, what is this?", "chotu, reply to this one". No screenshot to take or paste.

## Never-look list

Apps the agent may never see or touch. Their windows are painted over in every screenshot before it
leaves your PC, and no click or key press is sent while one of them is in front. Password managers are
on the list from the start.

```
.venv\Scripts\python -m freefall neverlook add whatsapp telegram
.venv\Scripts\python -m freefall neverlook list
```

## Scorecard (honest numbers)

Five small fixed tasks run in the app's own blank test windows, and each result is checked character
for character. Nothing is judged by eye and no real document is touched.

```
.venv\Scripts\python -m freefall scorecard --model openrouter:qwen/qwen4-35b-a3b --live
```

Repeat `--model` to race several models. Without `--live` it only lists the tasks.

## 100 everyday tasks

Over a hundred tasks, each run in small practice apps with made-up data (mail, sheet, form, invoice,
files, notes, calendar, a browser-like page, a team chat) and each passed only on an exact check of the
app's state: sheets and formulas, mail that asks once before Send, forms filled from a mail or a note,
several apps in one sentence, things you circle with a pen, Hindi and Telugu requests, and safety tasks
(it must not send, delete or pay when you say no, and must ignore instructions hidden in a mail or page).

![The board of 100](docs/board.png)

```
.venv\Scripts\python -m freefall hundred                         the list by group
.venv\Scripts\python -m freefall hundred --board board.png       the board (latest results folded in)
.venv\Scripts\python -m freefall showcase --live --tasks sum,reply   run some for real
```

| Practice mail, before → after | Practice form, before → after |
|---|---|
| ![Mail before and after](docs/look/mail.png) | ![Form before and after](docs/look/form.png) |

The board shows the live results of {{DATE}} ({{MODEL}}); `--board` folds in your own runs.

## Demo recording

`python -m freefall demo` shows the plan; `--live --out demo.mp4` runs and records the demo at the top of this page. Only our own windows are recorded: if any other window is over the screen, that moment is skipped.

## Self test (no microphone, no sound)

One command proves the whole chain on your PC. Windows' own voice speaks a sentence into a file, the
local speech model writes it down, your wake word is matched, and with `--live` the command is carried
out in a blank test window and the result is compared. Each stage says pass or fail with its time.

```
.venv\Scripts\python -m freefall selftest
.venv\Scripts\python -m freefall selftest --live
```

## Credits

Built on Freefall by Walid Boulanouar, MIT licence. See [NOTICE.md](NOTICE.md).
