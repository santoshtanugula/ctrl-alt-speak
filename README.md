# Numbered controls: Windows evidence (PR 101)

Our own practice apps (made-up data) in a throwaway Chrome profile, 20 Dec 2026, Windows 11, 150% scaling.
Badges come from `controls.front_controls()` + `controls.number()` + `controls.draw()`, cropped to the Chrome window.
Branch state: numbered-controls at 1221d66 (typing boxes badged at their far end; badges kept on the window; practice Chrome with --force-renderer-accessibility).

- `mail-numbers.png`: practice Mail, 17 controls numbered on the first call (~120 ms), none of Chrome's own.
- `calendar-numbers.png`: practice Calendar, 14 controls numbered on the first call (~125 ms), none of Chrome's own.

All 31 click points were checked against the page's own `getBoundingClientRect()`: every one lands inside
the right element, within 1.1 CSS px of its centre.
