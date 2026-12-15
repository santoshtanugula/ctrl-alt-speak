# Ctrl+Alt+Speak

**Talk to your Windows PC. Point with your pen. It does the work.**
Open source, any AI model, built on [Freefall](https://github.com/walidboulanouar/freefall).

> Status: early. Practice mode and live control both work on a real Windows 11 PC; see the scorecard and self test below.

![A spoken sentence typed into the test window in a few seconds](docs/selftest.gif)

Real recording from a Windows 11 PC, in real time: the built-in self test speaks a sentence (Windows' own
voice, from a file), the local speech model hears the wake word, and the model types into a blank test
window. Make your own with `python -m freefall selftest --live --record my.gif`.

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
| Price | Free (you pay only your model, free models work) |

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

## Floating icon

A small dot that stays on top and shows what the assistant is doing. It never takes the keyboard.

![The floating icon: asleep, listening, heard you, working, done](docs/icon-states.png)

Real pictures from a Windows 11 PC.

| Colour | Meaning |
|---|---|
| Grey | Asleep: the microphone is closed |
| Blue | Listening for your wake word |
| Green | Heard you: shows what it understood |
| Orange | Working: say "stop" or tap the dot |
| Purple | Asking before a risky step: say "yes" or "no" |

```
.venv\Scripts\pythonw -m freefall orb            (practice mode)
.venv\Scripts\pythonw -m freefall orb --live     (really does what you say)
```

Tap with mouse or pen to sleep or wake it, drag to move it, right-click to close it.
Before a risky step it turns purple and waits for your "yes" or "no".

It also talks back: short answers are spoken with Windows' own voice and shown next to the dot.
Add `--no-voice` to keep it silent and only show them.
For a one-click start, `python -m freefall shortcut` puts a Ctrl+Alt+Speak shortcut on the Desktop
and in the Start menu. Add `--startup` if you want the icon to open each time Windows starts.

## Circle it and say it

Double-tap the icon (or say "chotu, look here"), circle something with your pen or mouse, then say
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
