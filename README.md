# Clip material: scenario 10, one clean take

The person's own phrasing, said in pieces: "chotu" / "can you open the mail practice app" / "and reply to Priya saying thanks" / "and send it", then "yes, send it" when the bar asks "Press Send?". This is a recorded test voice, not a real person. Priya and Tinbird are made up.

Ran live in our practice mail web app (throwaway Chrome) with the real bar, on the cheap default model. The take passed its exact check: one mail sent to priya@example.com saying thanks.

- `frames/app/`: the practice Chrome window as it draws itself (PrintWindow), about 10 a second. Nothing else on the screen can be in these pictures.
- `frames/bar/`: the bar drawn by itself inside its own process, as PNGs. The see-through parts are transparent.
- `timeline.json`, all times in ms from the first frame:
  - every frame (with the window's rect on screen)
  - every bar frame
  - the pointer, ring and glow rects (our overlays are separate windows)
  - phrases said (start/end) and heard (text as written by the speech model)
  - what was passed to the task
  - bar caption changes
  - lines the bar spoke, and when its voice played
  - the result
- `user-speech.wav`: the recorded test voice, as fed to the mic.
- `bar-voice.wav`: the bar's own voice: "On it." and the task's spoken line.
- `mic-as-heard.wav`: the two together, as the bar heard them.
- All three WAVs start at `audio.*.starts_ms` in the timeline.
