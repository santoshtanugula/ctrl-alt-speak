# Clip material: one clean take

The person says it in pieces: "chotu" / "reply to Priya's mail" / "say thanks, the venue looks great" / "and send it", then "yes, send it" when the bar asks "Press Send?". This is a recorded test voice, not a real person. Priya and Tinbird are made up.

Built with captions from #107 (echo-task-voice 58faa86 merged locally). Fastest clean take of 4. Ran live in our practice mail web app (throwaway Chrome, fitted window) with the real bar, on the cheap default model.

The take passed its exact check: one mail went to priya@example.com with the body "Thanks Priya, the venue looks great!". The bar asked one question, and no "can't find" line was spoken.

- `frames/app/`: the practice Chrome window as it draws itself (PrintWindow), about 10 a second. Nothing else on the screen can be in these pictures.
- `frames/bar/`: the bar drawn by itself inside its own process, as PNGs. The see-through parts are transparent.
- `frames/overlay/`: our pointer and glow, each drawn by itself, as PNGs.
  - Each picture is the whole overlay window, mostly transparent.
  - Lay it at its `rect`.
  - `at` is the middle of what it paints.
  - No show-me ring this take.
- `timeline.json`, all times in ms from the first frame:
  - app frames (with the window's rect on screen)
  - bar frames
  - overlay frames
  - phrases said (start/end) and heard (text as the speech model wrote it)
  - what was passed to the task
  - bar caption changes
  - lines the bar spoke, and when its voice played
  - task start and exit
  - the result
  - `app_changed_after_yes_ms`: the first new app picture after the spoken yes, the one showing "Sent (1)"
- `user-speech.wav`: the recorded test voice, as fed to the mic.
- `bar-voice.wav`: the bar's own voice: "On it." and the task's spoken line.
- `mic-as-heard.wav`: the two together, as the bar heard them.
- All three WAVs start at `audio.*.starts_ms` in the timeline.
- Screen rects are in screen pixels: 1920×1080 at 150%.

## real-r1/ and real-r2/: real public pages (Wikipedia), read-only

Our own throwaway Chrome window (fresh profile, no sign-in), same capture method and files as above.

- **real-r1**: "chotu" / "open Wikipedia" / "and search for Charminar".
  - It typed the address, searched, and ended on the Charminar article.
  - 5.5 s to first action, 48.1 s to done, 5 turns.
- **real-r2**: on the Wikipedia main page, "chotu, search for Hyderabad" / "and tell me which state it is in".
  - It said: "Hyderabad is in the state of Telangana, India."
  - 7.8 s to first action, 18.0 s to done, 2 turns.

The tab reads "Web · Practice" in both. The test holds the page title at that name so its window guard, which goes by the exact window title, keeps working after each navigation. A real page would show its own title there.

## real-r3/ and real-r6/: real public pages, read-only (#109 at 5e7d776)

- **real-r3**: on the Wikipedia Hyderabad article, "chotu, scroll down to the History section".
  - Three scrolls down, then History is on screen (scrollY 1248).
  - 14.9 s to done, 3 turns.
- **real-r6**: on DuckDuckGo, "chotu, search for the history of Charminar" / "and open the first result".
  - It typed the search, then opened the first ordinary result: the Wikipedia Charminar article.
  - 20.5 s to done, 2 turns.

Same capture and timeline as above. The tab reads "Web · Practice" for the same reason as in real-r1 and real-r2.

## real-jump/: jump to a named part of a real page, no model (#109 at a3ef2b9 + jump-fix 9d2dfcc)

On the Wikipedia Hyderabad article, with a 2 s pause between phrases:
1. "chotu, scroll down to the History section" → "Here is History."
2. "chotu, jump to Demographics" → "Here is Demographics."
3. "chotu, scroll to the top" → "At the top."

- No task was started and no model was called (cost $0.00).
- The take is trimmed at 21.5 s, because nothing happens after the last line.
- The bar's own lines came back merged into the next phrase ("Here is history. Chotu jumped to demographics."). The bar dropped them (jump-fix).

## real-jump-2/: the jump scene with the polished bar

This is the same Wikipedia scene as `real-jump/`, re-recorded with the polished bar (#113). The take is trimmed to the first 19 s; the scene itself is about 15 s.

The user says "Chotu, scroll down to the History section", then "Chotu, jump to Demographics", then "Chotu, scroll to the top".
- No model is used: each reply comes from the jump path.
- The bar shows what it understood ("Jump to History", "Got it"), then a check with "Here is History."
- A mint glow shows round each heading after the jump. It is the `flash` entries in `overlay_frames`, each with its screen rect, the same as the pointer and ring frames.

Audio is in `user-speech.wav`, `mic-as-heard.wav` and `bar-voice.wav`. The timeline is `timeline.json`.
