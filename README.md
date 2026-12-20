# Numbered controls: Windows evidence (PR 101)

Our own practice apps (made-up data) in a throwaway Chrome profile, 20 Dec 2026, Windows 11, 150% scaling.
Badges come from `controls.front_controls()` + `controls.number()` + `controls.draw()`, cropped to the Chrome window.

- `mail-numbers.png`: practice Mail, 30 controls numbered.
- `calendar-numbers.png`: practice Calendar, 27 controls numbered.

Every page control (17 in Mail, 14 in Calendar) was checked against the page's own
`getBoundingClientRect()`: all 31 click points land inside the right element, within 1.1 CSS px of its centre.
