# Ctrl+Alt+Speak

**Talk to your Windows PC. Point with your pen. It does the work, in your apps, and asks before anything risky.**
Open source, any AI model, built on [Freefall](https://github.com/walidboulanouar/freefall).

| Say it | It works where you can see it | Ask, don't click |
|---|---|---|
| ![The bar: working](docs/bar-working.png) | ![Its own pointer](docs/pointer.png) | ![Show me: the Send button outlined](docs/show-me.png) |
| A glass bar shows what it heard and what it is doing | Its own arrow glides to each click, so you can follow | "Where is Send?" outlines it instead of clicking |
| ![Asking before Send](docs/bar-asking.png) | ![Practice mail app](docs/app-mail.png) | ![The board of 100](docs/board.png) |
| Before send, delete or pay it asks, and waits for your "yes" | Nine practice apps with made-up data to try it safely | 100+ everyday tasks, each with an exact check |

![A spoken sentence typed into the test window in a few seconds](docs/selftest.gif)

Real recording from a Windows 11 PC, in real time: Windows' own voice speaks a sentence into a file, the
local speech model hears the wake word, and the model types into a blank test window.
Make your own with `python -m freefall selftest --live --record my.gif`.

## Where it stands (honest)

| | Status |
|---|---|
| Your own wake word, on your PC, in English | **Works**: tested by the self test |
| Wake word and commands in Hindi or Telugu | **Coming**: Hindi heard about 7 times in 12 in a first test; needs a bigger speech model |
| Typing, switching windows, replacing text in test windows | **Works**: live scorecard, checked letter for letter |
| Glass bar, natural voice (Kokoro, on your PC), settings by voice | **Works**: tested; pictures above are real |
| Show-me outline on the exact button | **Works**: live check on the practice mail |
| Asks before send, delete, pay; text on a page can't change its settings | **Works**: tested, including planted instructions |
| The 100 practice tasks run by a model end to end | **Coming**: all built and checked offline; live runs next |
| The 85-second demo video | **Coming**: script is ready, recording next |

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

## Install (one step)

Needs the official Python 3.11+ from [python.org](https://www.python.org/downloads/windows/)
(Windows Smart App Control blocks unsigned builds).

1. Download this repository and open its folder.
2. Double-click **Install.cmd**.

It sets everything up inside this folder, asks for the word you want to call it by, downloads the
speech model once, and puts a **Ctrl+Alt+Speak** icon on your Desktop. It starts in practice mode,
which clicks nothing.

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

## Live mode (acts while you are still speaking): in testing

Start the bar with `--live-mode`. After you say the wake word, a realtime model (Gemini Live) hears the rest of your request and sees the window in front, and it starts acting before you finish the sentence. Corrections like "no, Demographics, not History" are followed mid-action.

- **Nothing before the wake word.** Until the bar hears "Chotu" on this PC, no sound and no picture leaves it. That is the difference from always-on assistants.
- **The window in front only.** The model sees only the window in front. A never-look app shows nothing, and in practice runs nothing but the practice windows is shown.
- **Same safety as a task.** Every click and key goes through the same safety gate as a task. Send, Delete and Pay are asked about first.
- **When it closes.** The session closes after 20 s without speech, on "stop", or on Esc twice.
- **Voice.** Replies are spoken in the bar's own voice.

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

**Coming:** the board above shows every task built but not yet run live by a model; the live results will replace it.

## Demo recording

**Coming:** `python -m freefall demo` shows a five-scene, 85-second demo; `--live --out demo.mp4` runs and records
it. Only our own windows are recorded: if any other window is over the screen, that moment is skipped.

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
