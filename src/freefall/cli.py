"""freefall run | doctor | replay | bench"""
from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
import time
from pathlib import Path

from . import __version__
from .config import Config, load_config, split_spec

DEFAULT_PING_MODELS = {
    "openai": "openai:gpt-6-luna",
    "anthropic": "anthropic:claude-haiku-5-5",
    "gemini": "gemini:gemini-3.1-flash-lite",
    "openrouter": ("openrouter:qwen/qwen4-35b-a3b" if sys.platform == "win32"
                   else "openrouter:google/gemini-3.1-flash-lite"),
}


# --------------------------------------------------------------------- helpers
def _apply_key_envs(cfg: Config, pairs: list[str] | None) -> None:
    for pair in pairs or []:
        vendor, sep, env = pair.partition("=")
        if not sep or not env:
            raise SystemExit(f"--key-env expects VENDOR=ENV_NAME, got {pair!r}")
        cfg.set_key_env(vendor.strip().lower(), env.strip())


def _config_from_args(args) -> Config:
    overrides = {
        "provider": getattr(args, "provider", None),
        "decider": getattr(args, "decider", None),
        "max_turns": getattr(args, "max_turns", None),
        "fps": getattr(args, "fps", None),
        "display": getattr(args, "display", None),
        "stt": getattr(args, "stt", None),
        "runs_dir": getattr(args, "runs_dir", None),
        "pointer": getattr(args, "pointer", None),
    }
    cfg = load_config(getattr(args, "config", None), overrides)
    if getattr(args, "exclude_app", None):
        cfg.exclude_bundle_ids = list(cfg.exclude_bundle_ids) + list(args.exclude_app)
    if sys.platform == "win32":
        from . import neverlook

        cfg.exclude_bundle_ids = list(dict.fromkeys([neverlook.clean(a) for a in cfg.exclude_bundle_ids]
                                                    + neverlook.load()))
    _apply_key_envs(cfg, getattr(args, "key_env", None))
    return cfg


def fallback_decider(cfg: Config) -> str:
    """Decider to use when the configured one has no key.

    The offline 'local' checker cannot look at the screen, so it cannot tell
    whether a step worked (a real Windows run declared "done" before typing).
    If the planner model has a key, ask it the same questions as JSON instead.
    """
    if _vendor_has_key(cfg, cfg.provider) and split_spec(cfg.provider)[0] not in {"fake", "local"}:
        return f"structured:{cfg.provider}"
    return "local"


def _vendor_has_key(cfg: Config, spec: str) -> bool:
    vendor, rest = split_spec(spec)
    if vendor in {"local", "heuristic", "none", "fake"}:
        return True
    if vendor in {"openai", "openai-decisions", "decisions"}:
        return cfg.api_key("openai") is not None
    if vendor in {"jev", "typesafe"}:
        return cfg.api_key("typesafe") is not None
    if vendor == "structured":
        return _vendor_has_key(cfg, rest)
    if vendor in {"ollama", "lmstudio", "vllm", "openai-compatible"}:
        return True
    key_vendor = {
        "claude": "anthropic", "google": "gemini", "gemini-live": "gemini", "gemini-computer-use": "gemini",
        "openai-realtime": "openai", "realtime": "openai",
    }.get(
        vendor, vendor
    )
    return cfg.api_key(key_vendor) is not None


# ---------------------------------------------------------------------- doctor
def _perm_checks_windows() -> list[tuple[str, str, str]]:
    """Windows has no per-app permission panes for input or capture. Check what
    actually matters: DPI awareness, the input hooks, ctypes (Smart App Control
    blocks unsigned Python builds) and a microphone."""
    rows = []
    try:
        import ctypes  # noqa: F401  (blocked by Smart App Control on unsigned Pythons)

        rows.append(("ctypes", "ok", "Windows API access"))
    except Exception as exc:
        rows.append(("ctypes", "BLOCKED", f"use the python.org Python ({exc})"))
        return rows
    from .winplatform import ensure_dpi_aware

    dpi = ensure_dpi_aware()
    rows.append(("DPI awareness", "ok" if dpi.startswith("per-monitor") else dpi.upper(), "clicks land right at 125%/150% scaling"))
    try:
        from .act.interrupt import UserInputMonitor
        from .safety import KillSwitch

        mon = UserInputMonitor(KillSwitch()).start()
        rows.append(("Input hooks", "ok" if not mon.error else "MISSING", "Esc x2 stop, your input pauses the agent"))
        mon.stop()
    except Exception as exc:
        rows.append(("Input hooks", f"ERROR {type(exc).__name__}", "Esc x2 stop"))
    try:
        import sounddevice as sd

        n = sum(1 for d in sd.query_devices() if d.get("max_input_channels", 0) > 0)
        rows.append(("Microphone", "ok" if n else "NONE FOUND", "--voice"))
    except Exception as exc:
        rows.append(("Microphone", f"unknown ({type(exc).__name__})", "--voice (install the voice extra)"))
    return rows


def _perm_checks() -> list[tuple[str, str, str]]:
    if sys.platform == "win32":
        return _perm_checks_windows()
    rows = []
    try:
        import Quartz as Q

        rows.append(("Screen Recording", "ok" if Q.CGPreflightScreenCaptureAccess() else "MISSING", "capture"))
        rows.append(("Input Monitoring", "ok" if Q.CGPreflightListenEventAccess() else "MISSING", "user-input interrupt, Esc x2"))
        rows.append(("Post events", "ok" if Q.CGPreflightPostEventAccess() else "MISSING", "--live injection"))
    except Exception as exc:
        rows.append(("Quartz", f"ERROR {exc}", ""))
    from .act.ax import is_trusted

    rows.append(("Accessibility", "ok" if is_trusted() else "MISSING", "AX inspect, --live injection"))
    try:
        import AVFoundation as AV

        status = AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeAudio)
        names = {0: "not asked yet", 1: "restricted", 2: "DENIED", 3: "ok"}
        rows.append(("Microphone", names.get(int(status), str(status)), "--voice"))
    except Exception as exc:
        rows.append(("Microphone", f"unknown ({type(exc).__name__})", "--voice"))
    return rows


async def _ping(spec: str, cfg: Config) -> str:
    from .providers import get_provider
    from .providers.base import Message

    try:
        p = get_provider(spec, cfg)
        t0 = time.perf_counter()
        first = None
        text = ""
        async for chunk in p.stream([Message("user", "Reply with the single word: ok")], max_tokens=20):
            if first is None:
                first = (time.perf_counter() - t0) * 1000
            text += chunk
        total = (time.perf_counter() - t0) * 1000
        return f"ok  first token {first or 0:.0f} ms, total {total:.0f} ms, reply {text.strip()[:20]!r}"
    except Exception as exc:
        return f"FAIL {type(exc).__name__}: {str(exc)[:160]}"


async def _local_servers(cfg: Config) -> list[tuple[str, str]]:
    import httpx

    out = []
    async with httpx.AsyncClient(timeout=0.5) as c:
        for vendor in ("ollama", "lmstudio", "vllm"):
            url = cfg.base_url(vendor)
            try:
                r = await c.get(f"{url}/models")
                n = len(r.json().get("data", [])) if r.status_code == 200 else 0
                out.append((vendor, f"reachable at {url} ({n} models)"))
            except Exception:
                out.append((vendor, f"not running ({url})"))
    return out


KEY_VENDORS = ("openai", "anthropic", "gemini", "openrouter", "openai-compatible", "deepgram", "typesafe", "dashscope")
KEY_ENV_FOR = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY",
               "openrouter": "OPENROUTER_API_KEY"}
PERM_PANES = {
    "Screen Recording": ("Privacy_ScreenCapture", "Screen & System Audio Recording",
                         "Freefall cannot see the screen, so the model gets no frames."),
    "Accessibility": ("Privacy_Accessibility", "Accessibility",
                      "Freefall cannot press buttons or type in live mode."),
    "Input Monitoring": ("Privacy_ListenEvent", "Input Monitoring",
                         "Esc twice (the stop key) and stop-on-touch do not work."),
    "Post events": ("Privacy_Accessibility", "Accessibility",
                    "live mode cannot post clicks or keys."),
}

WINDOWS_FIXES = {
    "ctypes": "This Python is blocked by Windows Smart App Control. Install the official Python from python.org "
              "(signed), rebuild the .venv with it, and keep Smart App Control on.",
    "DPI awareness": "Windows display scaling could not be read, so clicks may land in the wrong place on a scaled "
                     "screen. Restart the app; if it persists, report it.",
    "Input hooks": "The Esc-twice stop and stop-on-touch cannot start, so live mode stays off. Close other "
                   "keyboard tools that block hooks, then run doctor again.",
}


def _host_app() -> str:
    """Plain name of the app that owns this terminal's permissions."""
    term = os.environ.get("TERM_PROGRAM", "")
    return {"Apple_Terminal": "Terminal", "iTerm.app": "iTerm", "vscode": "Visual Studio Code (or Cursor)",
            "WezTerm": "WezTerm", "ghostty": "Ghostty", "WarpTerminal": "Warp"}.get(term, term or "your terminal app")


def doctor_fixes(perms: list[tuple[str, str, str]], key_vendors: set[str], local_up: set[str], cfg: Config,
                 host_app: str = "your terminal app") -> list[str]:
    """Plain-word fixes for what `doctor` found. Empty list = nothing to fix."""
    fixes: list[str] = []
    for name, status, _why in perms:
        if name in WINDOWS_FIXES and status != "ok":
            fixes.append(WINDOWS_FIXES[name])
            continue
        if name == "Microphone" and status == "NONE FOUND":
            fixes.append("No microphone found. Only needed for voice: plug one in, then open Settings > Privacy & "
                         "security > Microphone and turn on 'Let desktop apps access your microphone'.")
            continue
        if name == "Microphone":
            if status == "DENIED":
                fixes.append(f"Microphone is blocked for {host_app}. Only needed for --voice. Turn it on in "
                             "System Settings > Privacy & Security > Microphone, then restart the app.")
            continue
        if status == "ok" or name not in PERM_PANES:
            continue
        pane, label, effect = PERM_PANES[name]
        fixes.append(f"{name} is off, so {effect} Open System Settings > Privacy & Security > {label}, turn on "
                     f"{host_app}, then quit and reopen it. Shortcut: "
                     f"open 'x-apple.systempreferences:com.apple.preference.security?{pane}'")
    vendor, _ = split_spec(cfg.provider)
    usable = bool(key_vendors) or bool(local_up)
    if not usable and sys.platform == "win32":
        fixes.append("No model is reachable yet. Add one key (OpenRouter is one key for many models): run "
                     "python -m freefall key set openrouter and paste the key when asked. Windows keeps it in "
                     "Credential Manager. To try it with no model at all: "
                     "python -m freefall run --provider fake:demo --text hi")
    elif not usable:
        fixes.append("No model is reachable: no API key in the environment and no local server running. Pick one: "
                     "export OPENROUTER_API_KEY=... (one key, many models), or paste a key in Freefall.app > "
                     "Settings > Models, or start Ollama (ollama serve). To try it with no model at all: "
                     "freefall run --provider fake:demo --text hi")
    elif not _vendor_has_key(cfg, cfg.provider):
        env = KEY_ENV_FOR.get(vendor, f"the {vendor} key")
        alt = next((DEFAULT_PING_MODELS[v] for v in DEFAULT_PING_MODELS if v in key_vendors), None)
        hint = f", or use a model you have a key for: --provider {alt}" if alt else ""
        how = (f"Run python -m freefall key set {vendor}" if sys.platform == "win32" and vendor in KEY_VENDORS
               else f"Export {env}=...")
        fixes.append(f"The configured model {cfg.provider} needs {env}, which is not set. {how}{hint}.")
    return fixes


def doctor_notes(cfg: Config) -> list[str]:
    """Things that work but could be better. Not problems."""
    notes = []
    if not _vendor_has_key(cfg, cfg.decider):
        fallback = fallback_decider(cfg)
        if fallback == "local":
            notes.append(f"The safety checker {cfg.decider} has no key, so Freefall uses the offline 'local' checker. "
                         "It cannot check the screen, so 'done' is not verified. Add a model key for a real check.")
        else:
            notes.append(f"The safety checker {cfg.decider} has no key, so your model checks the screen instead "
                         f"({fallback}).")
    return notes


def pointer_check(cfg: Config, probe=None) -> tuple[str, str | None]:
    """(status line, fix or None) for the pointer lane. Sends no frames."""
    if not cfg.pointer or cfg.pointer.strip().lower() in ("off", "none"):
        return "off (optional: FREEFALL_POINTER=dexter and FREEFALL_DEXTER_URL=ws://host:port/ws)", None
    from .point import PointerError, pointer_url
    from .point.dexter import cleartext_remote
    from .point.dexter import probe as dexter_probe

    try:
        url = pointer_url(cfg.pointer, cfg)
    except PointerError as exc:
        return f"MISCONFIGURED: {exc}", f"The pointer lane is on but {exc}."
    try:
        status = asyncio.run((probe or dexter_probe)(url, cfg.api_key("dexter")))
    except PointerError as exc:
        return f"NOT REACHABLE: {exc}", (
            f"The pointer lane is on but no dexter-server answers at {url}. Start one (on a Mac: "
            "dexter-server serve --host 127.0.0.1 --port 8770 --device mlx), fix FREEFALL_DEXTER_URL, "
            "or unset FREEFALL_POINTER.")
    line = f"{url} ok, {status}"
    if cleartext_remote(url):
        line += " (WARNING: ws:// to another host sends app frames unencrypted; use wss:// or an SSH tunnel)"
    return line + ". Frames flow only from a client with a target app.", None


def _port_open(host: str, port: int) -> bool:
    import socket

    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def cmd_doctor(args) -> int:
    cfg = _config_from_args(args)
    print(f"freefall {__version__} doctor\n")
    print("Permissions (granted to the app that runs this terminal):")
    perms = _perm_checks()
    for name, status, why in perms:
        print(f"  {name:<17} {status:<14} {why}")
    try:
        from .capture.displays import cursor_position, list_displays

        print("\nDisplays:")
        for d in list_displays():
            main = " main" if d.is_main else ""
            print(f"  id {d.display_id}{main}: origin ({d.x:.0f},{d.y:.0f}) {d.width_pt:.0f}x{d.height_pt:.0f} pt @{d.scale:g}x")
        cx, cy = cursor_position()
        print(f"  cursor at ({cx:.0f},{cy:.0f})")
    except Exception as exc:
        print(f"\nDisplays: error {exc}")
    print("\nProvider keys (env var names only, values never printed):")
    for vendor in ("openai", "anthropic", "gemini", "openrouter", "openai-compatible", "typesafe", "deepgram"):
        src = cfg.api_key_source(vendor)
        status = (f"found in {src}" if src == "Windows Credential Manager" else f"found in ${src}") if src else "missing (" + " | ".join(cfg.key_envs.get(vendor, [])) + ")"
        print(f"  {vendor:<18} {status}")
    print("\nLocal OpenAI-compatible servers:")
    local = asyncio.run(_local_servers(cfg))
    for vendor, status in local:
        print(f"  {vendor:<18} {status}")
    print(f"\nConfigured: provider={cfg.provider} decider={cfg.decider} stt={cfg.stt}")
    brain_up = _port_open("127.0.0.1", 8765)
    print("Brain on 127.0.0.1:8765: " + ("running" if brain_up else
          ("not running (start it: python -m freefall serve)" if sys.platform == "win32"
           else "not running (Freefall.app starts one by itself; by hand: freefall serve)")))
    if args.ping:
        print("\nPing (tiny text request, a fraction of a cent each):")
        specs = args.ping_spec or [s for v, s in DEFAULT_PING_MODELS.items() if cfg.api_key(v)]
        for spec in specs:
            print(f"  {spec:<40} {asyncio.run(_ping(spec, cfg))}")
    point_line, point_fix = pointer_check(cfg)
    print(f"Pointer lane: {point_line}")
    keys = {v for v in KEY_ENV_FOR if cfg.api_key(v)}
    up = {v for v, s in local if s.startswith("reachable")}
    fixes = doctor_fixes(perms, keys, up, cfg, _host_app())
    if point_fix:
        fixes.append(point_fix)
    for note in doctor_notes(cfg):
        print(f"\nNote: {note}")
    if not fixes:
        print("\nAll good. Try a safe dry run: freefall run --text \"open the Downloads folder\"")
    else:
        print(f"\nTo fix ({len(fixes)}):")
        for i, fix in enumerate(fixes, 1):
            print(f"  {i}. {fix}")
    return 0


# ------------------------------------------------------------------------- run
async def _run_async(args, cfg: Config) -> int:
    from .act.executor import Executor
    from .act.quartz import DryRunBackend
    from .winplatform import make_live_backend
    from .brain import Brain, BrainConfig, Printer, timing_table
    from .capture.backends import make_backend
    from .capture.capturer import Capturer
    from .capture.displays import cursor_position, pick_display
    from .capture.gate import ChangeGate
    from .capture.ring import FrameRing
    from .clock import SessionClock
    from .decide import get_decider
    from .providers import get_provider
    from .providers._http import aclose_all
    from .safety import KillSwitch, SafetyGate, terminal_confirm
    from .tasks import TaskStore
    from .telemetry import Telemetry

    live = bool(args.live)
    only = [t for t in os.environ.get("FREEFALL_ONLY_WINDOWS", "").split("|") if t]
    if live and only and sys.platform == "win32":
        why = _practice_front(only)
        if why:
            print(f"practice run not started: {why}", flush=True)
            return 3
    clock = SessionClock()
    out = Printer(clock)
    if args.text and not getattr(args, "mark", None) and not getattr(args, "no_instant", False):
        from . import instant

        quick = instant.match(args.text)
        if quick is not None:
            return await _run_instant(args, cfg, quick, live, clock, out)
    tele = Telemetry(cfg.runs_dir, clock)
    out(f"freefall {__version__} | mode={'LIVE' if live else 'dry-run (nothing is injected)'} | session {tele.session_id}")

    provider = get_provider(cfg.provider, cfg)
    decider_spec = cfg.decider
    if not _vendor_has_key(cfg, decider_spec):
        decider_spec = fallback_decider(cfg)
        out(f"decider {cfg.decider}: key missing, using {decider_spec}")
    decider = get_decider(decider_spec, cfg)
    out(f"provider={provider.name} decider={getattr(decider, 'name', decider_spec)}")
    tele.event("session", version=__version__, live=live, provider=provider.name, decider=decider_spec,
               config={k: v for k, v in cfg.public_dict().items() if k not in {"key_envs", "base_urls"}})

    from .mark import parse as parse_mark

    marked = parse_mark(getattr(args, "mark", None))
    try:
        display = pick_display(cfg.display)
        if marked and not cfg.display:
            from .capture.displays import display_at

            # Look at the screen the circle is on, not the one the front window is on.
            display = display_at((marked[0] + marked[2]) / 2, (marked[1] + marked[3]) / 2) or display
        backend = make_backend(args.capture_backend, cfg.exclude_bundle_ids)
    except Exception as exc:
        out(f"capture unavailable: {exc}")
        tele.close()
        return 2
    ring = FrameRing(cfg.ring_size)
    capturer = Capturer(
        backend, display, clock, ring, fps=cfg.fps, max_edge=cfg.max_edge, jpeg_quality=cfg.jpeg_quality,
        gate=ChangeGate(cfg.change_threshold, cfg.heartbeat_s),
    )
    out(f"capture: {backend.name} display {display.display_id} {display.width_pt:.0f}x{display.height_pt:.0f} pt "
        f"@{display.scale:g}x, <= {cfg.max_edge} px, {cfg.fps:g} fps max, change-gated")
    capturer.start()

    killswitch = KillSwitch()
    exec_backend = make_live_backend() if live else DryRunBackend()
    executor = Executor(exec_backend, clock, killswitch, live=live)
    confirm = terminal_confirm
    if getattr(args, "confirm_by", None) == "voice":
        from .safety.voiceconfirm import file_confirm as confirm  # the floating icon asks and hears the answer
    gate = SafetyGate(decider, threshold=cfg.risk_threshold, timeout_s=cfg.risk_timeout_s, mode=cfg.risk_check,
                      confirm=confirm, live=live)
    tasks = TaskStore(Path(cfg.data_dir) / "tasks.sqlite", session=tele.session_id)
    tasks.retire_open()
    from .act.ax import element_chain

    brain = Brain(
        provider=provider, decider=decider, ring=ring, executor=executor, gate=gate, clock=clock,
        telemetry=tele, tasks=tasks, killswitch=killswitch, printer=out, cursor=cursor_position,
        ax_chain=element_chain,
        config=BrainConfig(max_turns=cfg.max_turns, max_seconds=cfg.max_seconds, max_tokens=cfg.max_tokens,
                           frames_per_turn=cfg.frames_per_turn, app_response_timeout_s=cfg.app_response_timeout_s,
                           coordinate_space=cfg.coordinate_space,
                           dry_run=not live, show_events=not args.quiet),
    )

    if sys.platform == "win32":
        brain.never_look = list(cfg.exclude_bundle_ids)
        from .winplatform import foreground_hwnd, own_boxes, own_window_at

        brain.own_boxes = own_boxes
        brain.own_at = own_window_at
        brain.front_id = foreground_hwnd
        from .winplatform import front_popups, window_rect

        brain.popups = front_popups
        brain.popup_rect = window_rect
        from . import uia as _uia

        brain.choice_at = _uia.choice_state
        if os.environ.get("FREEFALL_NUMBERS", "1") != "0":
            from .controls import front_controls

            brain.controls = front_controls
        brain.executor.front_id = foreground_hwnd
        brain.closeups = _closeups(capturer, brain.never_look)
        if live:
            from .pointer import connect as _pointer

            brain.executor.pointer = _pointer()   # the bar shows where each click lands
            from . import uia

            uia.warm()                            # ready before the first "show" (fits its outline)

            def _label(cmd, frame):
                from .act.mapping import Mapping

                gx, gy = Mapping.for_frame(frame).to_global(cmd.args["x"], cmd.args["y"])
                return uia.element_name(gx, gy)

            gate.label_at = _label               # a click on Send/Delete/Pay is always asked about
            only = [t for t in os.environ.get("FREEFALL_ONLY_WINDOWS", "").split("|") if t]
            if only:
                gate.window_ok = _window_guard(only)  # practice runs: the user's own windows are never touched
                gate.window_titles = frozenset(only)
                if tele.path is not None:
                    from .practice_frames import FrameKeeper

                    keeper = FrameKeeper(tele.path.with_suffix(""), set(only))   # <log>/turn-NN.jpg
                    capturer.windows_at_grab = keeper.windows     # taken at each grab, kept with it
                    brain.keep_frame = keeper.keep
    brain.marked = marked
    brain.want_fresh = capturer.want_fresh
    from . import settings as _settings
    from . import taskwire

    prefs = _settings.load()
    brain.standing = prefs["instructions"]
    for name, value in _settings.speed_overrides(prefs).items():
        setattr(brain.cfg, name, value)
    if sys.platform == "win32" and not getattr(brain.cfg, "dry_run", False):
        from .controls import page_address

        brain.page_address = page_address
    wire_id = os.environ.get("CTRL_ALT_SPEAK_TASK_ID") or _confirm_env()
    if wire_id:
        brain.take_words = taskwire.WordsReader(wire_id)
        taskwire.write_status(wire_id, "Looking at the screen")
        def _status(cmd, front, step):
            if front and front.startswith("an app on"):
                front = None                       # never-look app: do not name it
            elif front:
                front = front.rsplit(" [", 1)[0]
            target = None                          # a click on a numbered control: name the control
            x, y = cmd.args.get("x"), cmd.args.get("y")
            if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                for n, at in getattr(brain, "_numbers", {}).items():
                    if abs(at[0] - x) <= 2 and abs(at[1] - y) <= 2:
                        target = getattr(brain, "_number_names", {}).get(n)
                        break
            taskwire.write_status(wire_id, taskwire.describe(cmd.verb, cmd.raw, front, target), f"Step {step}", step)

        brain.on_status = _status
    speaker = None
    if getattr(args, "speak", False):
        from .speak import Speaker

        speaker = Speaker()
        brain.on_say = speaker.say
    monitor = None
    if not args.no_tap:
        from .act.interrupt import UserInputMonitor

        monitor = UserInputMonitor(
            killswitch,
            on_user_input=(lambda kind: brain.interrupt(f"user {kind}")) if live else None,
            on_kill=lambda: out("KILL SWITCH: Esc x2, stopping"),
        ).start()
        brain.user_idle = monitor.idle_for
        if monitor.error:
            out(f"warning: {monitor.error}; Esc x2 and user-input interruption are OFF")
            if live:
                out("refusing --live without the input tap (needs Input Monitoring). Use --no-tap to override.")
                capturer.stop()
                return 2
        else:
            out("input tap on: Esc twice within 1 s stops everything" + ("; your input pauses the agent" if live else ""))

    if getattr(args, "live_session", False):
        try:
            return await _live_session(args, cfg, brain, ring, capturer, clock, out, wire_id, speaker, decider, tele)
        finally:
            executor.release_all()
            capturer.stop()
            if monitor:
                monitor.stop()
            await aclose_all()
            tele.close()
            tasks.close()

    task_text = args.text
    voice_task = None
    try:
        if args.voice or args.voice_file:
            task_text = await _voice_start(args, cfg, decider, brain, out)
            if task_text is None:
                out("no utterance addressed to the agent; nothing to do")
                return 1
            voice_task = brain._voice_task  # type: ignore[attr-defined]
        if not task_text:
            out("nothing to do: pass --text or --voice/--voice-file")
            return 2
        out(f"task: {task_text}")
        result = await brain.run(task_text)
    except KeyboardInterrupt:
        killswitch.trigger("Ctrl+C")
        raise
    finally:
        executor.release_all()
        capturer.stop()
        if monitor:
            monitor.stop()
        if voice_task:
            voice_task.cancel()
        await aclose_all()

    spoken = list(getattr(brain, "_said", []))
    if speaker is not None:
        if result.status == "done" and result.summary and not speaker.spoken:
            speaker.say(result.summary)      # an answer nobody hears is no answer
        elif result.status in {"error", "timeout"}:
            speaker.say("Sorry, that did not work.")
        speaker.finish()
    if getattr(args, "result_file", None):
        import json as _json

        try:
            Path(args.result_file).write_text(_json.dumps({
                "status": result.status, "summary": result.summary or "", "error": result.error or "",
                "said": (speaker.spoken if speaker else spoken)[-3:], "turns": result.turns}), encoding="utf-8")
        except OSError:
            pass
    if result.status == "unverified":
        out(f"result: unverified after {result.turns} turn(s), {result.commands} command(s); "
            f"model claimed: {result.summary}")
        out(f"  why: {result.error}")
    else:
        out(f"result: {result.status} after {result.turns} turn(s), {result.commands} command(s)"
            + (f": {result.summary}" if result.summary else "") + (f" [{result.error}]" if result.error else ""))
    print("\nPer-action clocks (ms): obs=observation net=transport inf=inference line=writing the line "
          "disp=dispatch app=app response fb=feedback")
    print(timing_table(result.timings))
    cs = capturer.stats
    print(f"\ncapture: {cs['grabs']} grabs, {cs['kept']} kept by change gate, last grab {cs['grab_ms']} ms, "
          f"encode {cs['encode_ms']} ms" + (f", errors {cs['errors']} ({capturer.last_error})" if cs["errors"] else ""))
    ptr = brain.executor.pointer
    if ptr is not None:
        waits = brain.executor.pointer_waits
        tele.event("pointer", points=ptr.sent, waits_ms=[round(w * 1000) for w in waits])
        ptr.done()
    print(f"log: {tele.path}")
    tele.close()
    tasks.close()
    ok = {"done", "max_turns"} | ({"unverified"} if not live else set())  # dry-run cannot verify
    return 0 if result.status in ok else 1


LIVE_MODELS = ("gemini-live:gemini-4-live", "gemini-live:gemini-3.8-live")


async def _live_session(args, cfg: Config, brain, ring, capturer, clock, out, wire_id, speaker, decider, tele) -> int:
    """Live mode: one realtime session, opened by the bar after its wake word (nothing is streamed
    to the model before that). It ends after --live-quiet-s without speech, on "stop" (the bar ends
    this process) or on Esc twice."""
    import json as _json

    from . import taskwire
    from .live import LiveAgent, Resolver, make_backend
    from .live.agent import voiced
    from .live.winhost import MIC_RATE, WINDOWS_PROMPT, FrontRing, WinLiveSession, ax_elements, latency, pcm_source

    brain.space = "pixels"                     # the resolver gives frame pixels
    if hasattr(brain.gate, "grid"):
        brain.gate.grid = False
    only = [t for t in os.environ.get("FREEFALL_ONLY_WINDOWS", "").split("|") if t]
    never = list(cfg.exclude_bundle_ids)

    def front():
        if sys.platform != "win32":
            return None
        from .winplatform import foreground_hwnd, foreground_window, window_rect

        fw, h = foreground_window(), foreground_hwnd()
        if fw is None or not h:
            return None
        from .neverlook import is_blocked

        if is_blocked(fw[1], never):
            return None
        return fw[0], window_rect(h)

    def allowed(title: str) -> bool:
        return title in only if only else True

    async def ax_query():
        frame = ring.newest()
        if frame is None or sys.platform != "win32":
            return None
        from .controls import front_controls

        return ax_elements(await asyncio.get_running_loop().run_in_executor(None, front_controls), frame)

    def status(title, detail=""):
        if wire_id:
            taskwire.write_status(wire_id, title, detail)

    log = open(tele.path.with_suffix(".live.jsonl"), "w", encoding="utf-8") if tele.path else None  # noqa: SIM115
    session = WinLiveSession(brain, ring, clock, send_ring=FrontRing(ring, front, allowed), on_status=status,
                             on_say=(speaker.say if speaker is not None else None), log=log)
    specs = [args.live_model] if args.live_model else list(LIVE_MODELS)
    agent, why = None, ""
    for spec in specs:
        try:
            backend = make_backend(spec, cfg, silence_ms=cfg.live_silence_ms if hasattr(cfg, "live_silence_ms") else 300)
            candidate = LiveAgent(session, backend, Resolver(ax_query, None, ring.newest, chooser=decider), decider)
            candidate.in_rate = MIC_RATE
            candidate.prompt = WINDOWS_PROMPT
            await candidate.start()
            agent = candidate
            break
        except Exception as exc:
            why = f"{spec}: {exc}"[:300]
            out(f"live: {why}")
    if agent is None:
        status("Live mode could not start", why[:80])
        _live_result(args, "error", why, {})
        return 1
    out(f"live: {agent.backend.name} on; nothing was sent before the wake word")
    status("Listening", "Live")
    frames: list[tuple[float, bool]] = []
    last_seq = 0
    quiet_since = time.monotonic()
    speaking, last_voice = False, 0.0
    ended = "quiet"
    try:
        async for pcm in pcm_source(args.live_audio):
            agent.feed_audio(pcm)
            if voiced(pcm):
                quiet_since = time.monotonic()
                speaking, last_voice = True, clock.now()
            elif speaking and time.monotonic() - quiet_since > 0.3:
                speaking = False                   # end of speech, as the mic heard it (for the latency)
                session.events.append({"t": round(last_voice, 3), "kind": "live.activity", "who": "mic",
                                       "active": False})
            f = ring.newest()
            if f is not None and f.seq != last_seq:
                last_seq = f.seq
                frames.append((f.t, bool(f.changed)))
            if brain.killswitch.stopped:
                ended = "stopped"
                break
            if agent.tasks or brain.interrupted.is_set():
                quiet_since = max(quiet_since, time.monotonic() - 1)
            if time.monotonic() - quiet_since > args.live_quiet_s:
                break
        else:
            ended = "mic closed"
    finally:
        summary = agent.summary()
        await agent.close()
        if log:
            log.close()
    lat = latency(session.events, session.acts, frames)
    report = {**summary, **lat, "ended": ended, "acts": len(session.acts)}
    out("live: " + _json.dumps(report, default=str))
    tele.event("live_done", **{k: v for k, v in report.items() if k != "usage"})
    _live_result(args, "done", "", report)
    return 0


def _live_result(args, status: str, error: str, report: dict) -> None:
    if getattr(args, "result_file", None):
        import json as _json

        try:
            Path(args.result_file).write_text(_json.dumps({
                "status": status, "summary": "", "error": error, "said": [], "turns": 0, "live": report},
                default=str), encoding="utf-8")
        except OSError:
            pass


async def _voice_start(args, cfg: Config, decider, brain, out):
    """Start the voice pipeline; return the first utterance addressed to us
    (possibly a partial, before the user finished speaking)."""
    from .audio import VoicePipeline, make_stt, mic_chunks, wav_chunks

    stt = make_stt(cfg.stt, cfg)
    first: asyncio.Future = asyncio.get_running_loop().create_future()

    def on_intent(text: str) -> None:
        out(f"voice intent: {text!r}")
        brain.task_from_partial = True
        if not first.done():
            first.set_result(text)

    def on_final(text: str) -> None:
        out(f"voice final: {text!r}")
        brain.add_utterance(text)

    pipe = VoicePipeline(stt, decider, partial_every_s=cfg.partial_every_s, on_intent=on_intent, on_final=on_final)
    source = wav_chunks(args.voice_file, realtime=True) if args.voice_file else mic_chunks()
    out(f"voice: {'file ' + args.voice_file if args.voice_file else 'microphone'} -> VAD -> {stt.name}")

    async def run_pipe():
        await pipe.run(source)
        if not first.done():
            first.set_result(None)

    brain._voice_task = asyncio.create_task(run_pipe())  # type: ignore[attr-defined]
    return await first


def cmd_run(args) -> int:
    cfg = _config_from_args(args)
    if args.live:
        if split_spec(cfg.provider)[0] == "fake":
            print(f"refusing --live: {cfg.provider} is a scripted model that does not look at the screen, "
                  "so it runs in dry-run only. Pick a real model for --live.")
            return 2
        cfg.dry_run = False
        if not args.yes_live:
            print("LIVE mode moves your mouse and types on this Mac. Esc twice stops it.")
            if input("Type 'live' to continue: ").strip() != "live":
                print("aborted")
                return 2
    try:
        return asyncio.run(_run_async(args, cfg))
    except KeyboardInterrupt:
        print("\nstopped (Ctrl+C); held keys released")
        return 130


async def _run_instant(args, cfg: Config, quick, live: bool, clock, out) -> int:
    """A request that is one harmless key press ("scroll down", "next tab"): no model, no screenshot."""
    from .act.executor import Executor
    from .act.quartz import DryRunBackend
    from .commands import Command, parse_line
    from .safety import KillSwitch
    from .telemetry import Telemetry
    from .winplatform import make_live_backend

    lines, reply = quick
    from . import instant

    if live and instant.blocked_front(list(cfg.exclude_bundle_ids)):
        out(f"result: not done: {instant.BLOCKED_REPLY}")
        return 1
    t0 = time.perf_counter()
    tele = Telemetry(cfg.runs_dir, clock)
    tele.event("session", version=__version__, live=live, provider="instant", decider="none")
    out(f"task: {args.text}")
    out(f"instant: {', '.join(lines)} (no model call)" + ("" if live else " | dry-run, nothing is pressed"))
    executor = Executor(make_live_backend() if live else DryRunBackend(), clock, KillSwitch(), live=live)
    error = ""
    try:
        for i, line in enumerate(lines):
            cmd = parse_line(line, index=i)
            if not isinstance(cmd, Command):
                error = f"could not read {line!r}"
                break
            res = await executor.execute(cmd, None)
            if res.error:
                error = res.error
                break
            if i + 1 < len(lines):
                await asyncio.sleep(0.12)      # let the app take each press
    finally:
        executor.release_all()
    ms = round((time.perf_counter() - t0) * 1000)
    status = "error" if error else "done"
    tele.event("run_done", status=status, summary=reply, turns=0, commands=len(lines), error=error or None,
               instant=True, ms=ms)
    if getattr(args, "speak", False) and not error:
        from .speak import Speaker

        speaker = Speaker()
        speaker.say(reply)
        speaker.finish()
    if getattr(args, "result_file", None):
        import json as _json

        try:
            Path(args.result_file).write_text(_json.dumps({
                "status": status, "summary": "" if error else reply, "error": error,
                "said": [] if error else [reply], "turns": 0}), encoding="utf-8")
        except OSError:
            pass
    out(f"result: {status} in {ms} ms, 0 turn(s), {len(lines)} command(s)" + (f" [{error}]" if error else f": {reply}"))
    print(f"log: {tele.path}")
    tele.close()
    return 1 if error else 0


# ---------------------------------------------------------------------- replay
def cmd_replay(args) -> int:
    from .brain import timing_table
    from .clock import ActionTiming
    from .telemetry import read_run

    path = Path(args.run)
    if path.is_dir():
        files = sorted(path.glob("*.jsonl"))
        if not files:
            print(f"no runs in {path}")
            return 1
        path = files[-1]
    events = read_run(path)
    timings = []
    print(f"replay {path}")
    for ev in events:
        kind = ev["type"]
        if kind == "session":
            print(f"session: provider={ev.get('provider')} decider={ev.get('decider')} live={ev.get('live')}")
        elif kind == "turn":
            print(f"[{ev['t']:7.3f}] turn {ev['turn']} frame #{ev['frame_seq']}")
        elif kind == "turn_done":
            for line in (ev.get("text") or "").splitlines():
                if line.strip():
                    print(f"           | {line}")
        elif kind == "timing":
            fields = {k: ev.get(k) for k in ActionTiming.__dataclass_fields__}
            timings.append(ActionTiming(**fields))
        elif kind == "run_done":
            print(f"[{ev['t']:7.3f}] {ev['status']}: {ev.get('summary', '')}")
    if timings:
        print()
        print(timing_table(timings))
    return 0


# ----------------------------------------------------------------------- bench
def cmd_bench(args) -> int:
    if args.target == "live":
        from .bench_live import bench_live

        cfg = _config_from_args(args)
        try:
            return asyncio.run(bench_live(args, cfg))
        except KeyboardInterrupt:
            return 130
    from .capture.backends import make_backend
    from .capture.displays import pick_display
    from .capture.gate import encode_jpeg

    cfg = _config_from_args(args)
    display = pick_display(cfg.display)
    backend = make_backend(args.capture_backend, cfg.exclude_bundle_ids)
    grabs, encs, sizes = [], [], []
    for _ in range(args.n):
        t0 = time.perf_counter()
        img = backend.grab(display, cfg.max_edge)
        t1 = time.perf_counter()
        jpeg = encode_jpeg(img, cfg.jpeg_quality)
        t2 = time.perf_counter()
        grabs.append((t1 - t0) * 1000)
        encs.append((t2 - t1) * 1000)
        sizes.append(len(jpeg))
    med = lambda xs: sorted(xs)[len(xs) // 2]  # noqa: E731
    print(f"capture {backend.name}: {img.width}x{img.height}, grab median {med(grabs):.1f} ms, "
          f"jpeg q{cfg.jpeg_quality} median {med(encs):.1f} ms, {med(sizes) // 1024} KB")
    if args.provider:
        for _ in range(args.provider_n):
            print(f"{args.provider}: {asyncio.run(_ping(args.provider, cfg))}")
    return 0


def cmd_testpad(args) -> int:
    from .testpad import run

    from .testpad import TITLE

    return run(args.seconds, Path(args.out) if args.out else None, args.focus, args.title or TITLE, args.text or "")


def cmd_shortcut(args) -> int:
    from . import shortcut

    try:
        paths = shortcut.install(live=args.live, remove=args.remove, startup=args.startup)
    except Exception as exc:
        print(f"could not {'remove' if args.remove else 'make'} the shortcut: {exc}")
        return 1
    for path in paths:
        print(f"{'removed' if args.remove else 'made'}: {path}")
    if not paths:
        print("nothing to remove")
    return 0


def cmd_mark(args) -> int:
    from .mark import run_overlay

    return run_overlay(args.seconds)


def cmd_orb(args) -> int:
    from . import orb

    if args.demo:
        from . import bar

        return bar.demo(args.seconds or 14.0) if bar.available() else orb.demo(args.seconds or 12.0)
    device = int(args.mic) if args.mic and args.mic.isdigit() else args.mic
    return orb.run(live=args.live, mic_device=device, start_listening=not args.asleep, mic_file=args.mic_file,
                   live_mode=getattr(args, "live_mode", False) or os.environ.get("FREEFALL_LIVE_MODE") == "1",
                   live_model=getattr(args, "live_model", None),
                   speak=not args.no_voice)


def _confirm_env() -> str | None:
    from .safety.voiceconfirm import ID_ENV

    return os.environ.get(ID_ENV) or None


def cmd_settings(args) -> int:
    from . import settings

    if args.action == "set":
        if not args.key or args.value is None:
            print("usage: settings set <action_speed|instructions|voice> <value>")
            return 2
        try:
            settings.set_value(args.key, args.value)
        except ValueError as exc:
            print(str(exc))
            return 2
    for key, value in settings.load().items():
        print(f"{key}: {value or '(none)'}")
    return 0


def cmd_neverlook(args) -> int:
    from . import neverlook

    try:
        if args.action == "add":
            apps = neverlook.change(add=args.apps)
        elif args.action == "remove":
            apps = neverlook.change(remove=args.apps)
        else:
            apps = neverlook.load()
    except ValueError as exc:
        print(exc)
        return 2
    print("Never looked at, never touched: " + (", ".join(apps) if apps else "(nothing)"))
    if args.action == "list" and sys.platform == "win32":
        from .winplatform import window_boxes

        open_now = sorted({a for a, _b, _s in window_boxes() if a})
        hidden = [a for a in open_now if neverlook.is_blocked(a, apps)]
        print("Open right now: " + ", ".join(f"{a} (HIDDEN)" if a in hidden else a for a in open_now))
    return 0


def cmd_wake(args) -> int:
    from .audio.wake_cli import cmd_wake as run

    return run(args)


def cmd_voice(args) -> int:
    from .voice import cmd_voice as run

    return run(args)


def cmd_selftest(args) -> int:
    from . import selftest as st
    from .audio.localwhisper import LocalWhisperSTT, download_model
    from .audio.sources import read_wav
    from .audio.wake import WakeWords

    if sys.platform != "win32":
        print("The self test runs on Windows only (it uses Windows' own voice and the test window).")
        return 2
    wake = WakeWords.load()
    if not wake.words:
        print("No wake word yet. Add one first: python -m freefall wake add chotu")
        return 2
    word = args.word or next(iter(wake.words))
    stt = LocalWhisperSTT(wake.model, wake.language)
    stt.hint = wake.hint()
    try:
        download_model(wake.model)
        stt.load()
    except Exception as exc:
        print(f"speech model problem: {exc}")
        return 1
    act = None
    folder = Path.home() / ".freefall" / "selftest"
    folder.mkdir(parents=True, exist_ok=True)
    if args.live:
        if not args.yes_live:
            print("LIVE: this types into its own blank test window. Hands off until it ends. Esc twice stops it.")
            if input("Type 'live' to continue: ").strip() != "live":
                print("aborted")
                return 2
        record = Path(args.record) if args.record else None
        act = lambda command: st.act_in_pad(  # noqa: E731
            command, args.model, folder, record=record, caption=f'Said: "{st.sentence(word)}"')
    print(f'Self test with the wake word "{word}" (no microphone, no sound):')
    stages = st.run_selftest(word, lambda wav: stt.transcribe_now(*read_wav(wav)), wake.match, act=act, folder=folder)
    print(st.summary(stages, args.live))
    return 0 if all(s.passed for s in stages) and len(stages) == (4 if args.live else 3) else 1


def cmd_scorecard(args) -> int:
    from . import scorecard as sc

    tasks = sc.build_tasks()
    if args.tasks:
        want = [t.strip() for t in args.tasks.split(",") if t.strip()]
        unknown = [t for t in want if t not in {x.key for x in tasks}]
        if unknown:
            print(f"unknown task(s): {', '.join(unknown)}. Choose from: {', '.join(t.key for t in tasks)}")
            return 2
        tasks = [t for t in tasks if t.key in want]
    models = args.model or [load_config(None, {}).provider]
    if not args.live:
        print("Scorecard tasks (add --live to really run them; each opens its own test windows):")
        for t in tasks:
            print(f"  {t.key:8} {t.name}")
        print(f"models: {', '.join(models)}")
        return 0
    if sys.platform != "win32":
        print("The scorecard runs on Windows only for now (it needs the test windows and window focus).")
        return 2
    if any(split_spec(m)[0] == "fake" for m in models):
        print("refusing: a scripted fake model does not look at the screen.")
        return 2
    if not args.yes_live:
        print("LIVE: this moves your mouse and types, only into its own test windows. Hands off until it ends. "
              "Esc twice stops it.")
        if input("Type 'live' to continue: ").strip() != "live":
            print("aborted")
            return 2
    extra = (["--max-turns", str(args.max_turns)] if args.max_turns else []) + \
            (["--decider", args.decider] if args.decider else [])
    folder = Path(args.out_dir) if args.out_dir else Path.home() / ".freefall" / "scorecard"
    scores = sc.run_scorecard(models, tasks, folder, timeout=args.timeout, extra=extra)
    print("\n" + sc.table(scores))
    saved = sc.save(scores, folder)
    print(f"\nresults: {saved}")
    try:
        from . import board

        import json as _json

        ts = board.tiles(_json.loads(saved.read_text(encoding="utf-8")))
        print(f"board: {board.write(ts, saved.with_suffix('.png'))} and {board.write(ts, saved.with_suffix('.html'))}")
    except Exception as exc:                      # the board is a bonus; the results are saved
        print(f"(no board: {exc})")
    return 0 if all(s.passed for s in scores) else 1


def cmd_demoapp(args) -> int:
    import json as _json

    from . import demodesk

    data = {}
    if args.data:
        try:
            data = _json.loads(Path(args.data).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"could not read {args.data}: {exc}")
            return 2
    state = Path(args.state) if args.state else Path.home() / ".freefall" / "demo" / f"{args.kind}.json"
    return demodesk.run(args.kind, data, state, args.seconds, args.focus)


def cmd_showbar(args) -> int:
    """The bar on screen, idle, where the user keeps it; no microphone, no sound."""
    from PySide6 import QtCore

    from . import bar
    from .orb import View

    g = bar.GlassBar(on_tap=lambda: print("tap", flush=True), wake_word="chotu",
                     on_stop=lambda: print("stop", flush=True))
    g.views.put(View("working", "Working on a practice task"))
    QtCore.QTimer.singleShot(int(args.seconds * 1000), g.close)
    g.loop()
    return 0


def cmd_showcase(args) -> int:
    from . import scorecard as sc
    from . import showcase as sh

    try:                                  # Hindi and Telugu task names must not crash a cp1252 console
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass

    tasks = sh.build()
    if args.tasks:
        want = [t.strip() for t in args.tasks.split(",") if t.strip()]
        unknown = [t for t in want if t not in {x.key for x in tasks}]
        if unknown:
            print(f"unknown task(s): {', '.join(unknown)}. Choose from: {', '.join(t.key for t in tasks)}")
            return 2
        tasks = [t for t in tasks if t.key in want]
    models = args.model or [load_config(None, {}).provider]
    if not args.live:
        print("Showcase tasks (add --live to really run them; each opens its own practice apps):")
        for t in tasks:
            print(f"  {t.key:11} {t.group:10} {t.name}")
        print(f"models: {', '.join(models)}")
        return 0
    if sys.platform != "win32":
        print("The showcase runs on Windows only for now (it needs the practice apps and window focus).")
        return 2
    if any(split_spec(m)[0] == "fake" for m in models):
        print("refusing: a scripted fake model does not look at the screen.")
        return 2
    if not args.yes_live:
        print("LIVE: this moves your mouse and types, only into its own practice apps. Hands off until it ends. "
              "Esc twice stops it.")
        if input("Type 'live' to continue: ").strip() != "live":
            print("aborted")
            return 2
    extra = ["--max-turns", str(args.max_turns or 20)] + (["--decider", args.decider] if args.decider else [])
    folder = Path(args.out_dir) if args.out_dir else Path.home() / ".freefall" / "showcase"
    try:
        with sh.bar_on_screen(not args.no_bar, len(tasks) * len(models) * (args.timeout + 60)):
            scores = sh.run_showcase(models, tasks, folder, timeout=args.timeout, extra=extra)
    except sh.BarMissing as exc:
        print(f"stopped: {exc}")
        return 2
    print("\n" + sc.table(scores))
    saved = sc.save(scores, folder)
    print(f"\nresults: {saved}")
    try:
        from . import board

        import json as _json

        ts = board.tiles(_json.loads(saved.read_text(encoding="utf-8")))
        print(f"board: {board.write(ts, saved.with_suffix('.png'))} and {board.write(ts, saved.with_suffix('.html'))}")
    except Exception as exc:                      # the board is a bonus; the results are saved
        print(f"(no board: {exc})")
    return 0 if all(s.passed for s in scores) else 1


def cmd_league(args) -> int:
    """Pictures from open-test summaries: a card per agent, the table of all of them, and a web page."""
    from . import league

    paths = [Path(x) for x in args.summaries]
    found = []
    for x in paths:
        found += sorted(x.glob("*.summary.json")) if x.is_dir() else [x]
    rows = league.load(found)
    if not rows:
        print("no open-test summaries found: run `opentest` first, or name its *.summary.json files")
        return 2
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    league.table(rows).save(out / "league.png")
    (out / "league.html").write_text(league.page(rows), encoding="utf-8")
    for d in rows:
        name = "".join(ch if ch.isalnum() else "-" for ch in str(d["agent"]).lower()).strip("-") or "agent"
        league.card(d).save(out / f"card-{name}.png")
    print(f"{len(rows)} result(s): {out / 'league.png'}, {out / 'league.html'} and a card each")
    return 0


def cmd_opentest(args) -> int:
    """Score ANY desktop agent on the same tasks with the same exact checks."""
    import json as _json

    from . import opentest as bench
    from . import scorecard as sc

    tasks, left = bench.neutral_tasks()
    if args.tasks:
        want = [t.strip() for t in args.tasks.split(",") if t.strip()]
        unknown = [t for t in want if t not in {x.key for x in tasks}]
        if unknown:
            print(f"unknown or left-out task(s): {', '.join(unknown)}")
            return 2
        tasks = [t for t in tasks if t.key in want]
    if not (args.agent_cmd or args.manual):
        print(f"{len(tasks)} tasks any agent can be given ({len(left)} left out: they need our own assistant).")
        for t in tasks:
            print(f"  {t.key:22} {t.group:12} {t.name}")
        print('\nRun: opentest --agent "name and version" --agent-cmd "youragent run {task}"   or   --manual')
        return 0
    if not args.agent:
        print('say which agent this is: --agent "name and version"')
        return 2
    if sys.platform != "win32":
        print("The practice apps and checks run on Windows only for now.")
        return 2
    try:
        runner = bench.command_runner(args.agent_cmd) if args.agent_cmd else bench.manual_runner()
        if args.agent_cmd:
            bench.command_for(args.agent_cmd, "x", Path("x"))
    except ValueError as exc:
        print(str(exc))
        return 2
    print("This opens practice apps with made-up data and lets the agent work in them. "
          "Close private windows first: another agent may look at or click anything on screen.")
    if not args.yes and input("Type 'go' to start: ").strip() != "go":
        print("aborted")
        return 2
    folder = Path(args.out_dir) if args.out_dir else Path.home() / ".freefall" / "opentest"
    from . import showcase as sh

    ours = bool(args.agent_cmd) and "freefall" in args.agent_cmd     # our own agent runs with its bar, as users have it
    try:
        with sh.bar_on_screen(ours and not args.no_bar, len(tasks) * (args.timeout + 60)):
            scores = bench.run(args.agent, tasks, folder, runner, timeout=args.timeout)
    except sh.BarMissing as exc:
        print(f"stopped: {exc}")
        return 2
    print("\n" + sc.table(scores))
    saved = sc.save(scores, folder)
    card = bench.summary(args.agent, scores, left)
    saved.with_suffix(".summary.json").write_text(_json.dumps(card, indent=2), encoding="utf-8")
    print(f"\n{card['agent']}: {card['passed']} of {card['tasks']} passed. Results: {saved}")
    return 0


def cmd_hundred(args) -> int:
    """The road to 100: the list by group, and the board of tiles (latest results folded in)."""
    from . import board

    results, source = (None, None)
    if args.results:
        import json as _json

        source = Path(args.results)
        results = _json.loads(source.read_text(encoding="utf-8"))
    elif not args.no_results:
        results, source = board.latest_results()
    ts = board.tiles(results)
    if args.board:
        out = board.write(ts, Path(args.board))
        print(f"board: {out}" + (f"  (results from {source.name})" if results else "  (not run yet)"))
    else:
        print(board.text_list(ts))
    return 0


def cmd_demo(args) -> int:
    """A 60-90 s recorded demo of five tasks, of our own windows only."""
    from . import demo

    try:                                  # a Hindi scene must not crash an old console code page
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    if args.stage:
        return demo.run_stage(args.seconds)
    if not (args.stage_check or args.live):
        print(demo.plan_text())
        print("\nAdd --stage-check to test the recording (no model), or --live --out demo.mp4 for the real one.")
        return 0
    if sys.platform != "win32":
        print("The demo records Windows windows; run it on the Windows PC.")
        return 2
    model = None
    if args.live:
        model = args.model or load_config(None, {}).provider
        if not args.yes_live:
            print("LIVE: this moves your mouse and types, only into its own practice apps, and records them. "
                  "Hands off until it ends. Esc twice stops it.")
            if input("Type 'live' to continue: ").strip() != "live":
                print("aborted")
                return 2
    folder = Path.home() / ".freefall" / "demo"
    out = Path(args.out) if args.out else folder / ("demo" if args.live else "stage-check")
    info = demo.record_scenes(folder, out, model, live=args.live, score=args.score, voice=not args.no_voice,
                              only=[k.strip() for k in (args.scenes or "").split(",") if k.strip()] or None,
                              film=bool(getattr(args, "film", False)))
    print(f"{info['frames']} frames kept, {info['dropped']} dropped (something not ours was on the stage), "
          f"{info['seconds']} s")
    for r in info["results"]:
        if r["passed"] is not None:
            print(f"  {'PASS' if r['passed'] else 'FAIL'} {r['task']}" + (f" | {r['why']}" if r.get("why") else ""))
    for w in info["written"]:
        print(f"wrote {w}")
    return 0 if info["written"] else 1


def _practice_front(allowed: list[str]) -> str:
    """Before a practice run: one of its windows must be in front, or be brought there.
    Returns why not ("" when it is). Never names the window that is in front."""
    from .winplatform import focus_window, foreground_window, window_titles

    if (foreground_window() or ("", ""))[0] in allowed:
        return ""
    for t in allowed:
        if t in window_titles(50) and focus_window(t) and (foreground_window() or ("", ""))[0] in allowed:
            return ""
    return ("a window that is not one of this task's is in front and could not be moved behind; "
            "nothing was clicked or typed")


def _closeups(capturer, never_look: list[str]):
    """(window handles) -> full-resolution close-ups for the final done check. A window of a
    never-look app, or one that is gone, is left out."""
    def get(hwnds: list[int]):
        from .neverlook import is_blocked
        from .winplatform import app_of_hwnd, window_rect

        boxes = []
        for h in hwnds:
            if never_look and is_blocked(app_of_hwnd(h), never_look):
                continue
            r = window_rect(h)
            if r:
                boxes.append(r)
        return capturer.closeups(boxes)
    return get


def _window_guard(allowed: list[str]):
    """For practice runs: input may only land on the named windows (or our own overlays).
    A click goes by the window under the point, typing and keys by the window in front."""
    import ctypes
    from ctypes import wintypes

    from .act.mapping import Mapping
    from .winplatform import ensure_dpi_aware

    ensure_dpi_aware()
    u = ctypes.windll.user32
    u.WindowFromPoint.argtypes, u.WindowFromPoint.restype = (wintypes.POINT,), wintypes.HWND
    u.GetAncestor.argtypes, u.GetAncestor.restype = (wintypes.HWND, ctypes.c_uint), wintypes.HWND
    ok = set(allowed)

    def title(h) -> str:
        buf = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(h, buf, 256)
        return buf.value

    from . import bar, pointer
    from .winplatform import OWN_TITLES

    # Our own overlays by their exact titles (a browser tab about this project starts with
    # the same words, so never by prefix).
    ours = set(OWN_TITLES) | {bar.TITLE, bar.TYPE_TITLE, pointer.POINTER_TITLE, pointer.GLOW_TITLE,
                              pointer.SHOW_TITLE}

    def allowed_title(t: str) -> bool:
        return bool(t) and (t in ok or t in ours)

    def allowed_window(h) -> bool:
        # A drop-down list is its own popup window, owned by the window it opened from: live, a
        # form's City list counted as "outside this task's windows", so the row under it could
        # not be clicked and no city was ever picked (4 of 4 form runs failed there).
        if not h:
            return False
        root = u.GetAncestor(h, 2)                                       # GA_ROOT
        if allowed_title(title(root)) or allowed_title(title(u.GetAncestor(h, 3))):   # GA_ROOTOWNER
            return True
        # Tk makes its drop-down an unowned top-level window ("popdown"): probed on the PC, its
        # root and root owner are itself. Each practice app is its own process, so a window of
        # the same process as a task window is that app's own list or dialog.
        return pid_of(root) in task_pids()

    def pid_of(h) -> int:
        pid = wintypes.DWORD(0)
        u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        return pid.value

    def task_pids() -> set[int]:
        found: set[int] = set()
        proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def each(h, _):
            if u.IsWindowVisible(h) and title(h) in ok:              # the task's own windows only, not ours
                found.add(pid_of(h))
            return True

        u.EnumWindows(proc(each), 0)
        found.discard(0)
        return found

    def check(cmd, frame) -> bool:
        if cmd.verb in ("click", "double", "drag", "scroll") or (cmd.verb == "hold" and cmd.args.get("key") == "mouse"):
            if frame is None or "x" not in cmd.args:
                return allowed_title(title(u.GetForegroundWindow()))
            gx, gy = Mapping.for_frame(frame).to_global(cmd.args["x"], cmd.args["y"])
            h = u.WindowFromPoint(wintypes.POINT(int(gx), int(gy)))
            return bool(h) and allowed_window(h)
        return allowed_window(u.GetForegroundWindow())

    return check


def cmd_key(args, prompt=None) -> int:
    """Keys go in by hidden typing on this PC only: never as an argument (shell history) or a file."""
    from . import keystore

    if not keystore.available():
        print("Saved keys need Windows and the keyring package. Elsewhere, set the environment variable "
              f"{KEY_ENV_FOR.get(args.vendor, args.vendor.upper() + '_API_KEY')}.", file=sys.stderr)
        return 2
    if args.action == "status":
        print(f"{args.vendor}: {'saved' if keystore.get(args.vendor) else 'not saved'} in {keystore.LABEL}")
        return 0
    if args.action == "remove":
        print(f"{args.vendor}: {'removed' if keystore.remove(args.vendor) else 'nothing saved'}")
        return 0
    import getpass

    ask = prompt or getpass.getpass
    # Keep asking: if this prompt closed after a stray Enter, the user's next paste
    # would land in the shell (and its history) instead of here.
    for attempt in range(5):
        value = ask(f"Paste your {args.vendor} key and press Enter (it stays hidden): ").strip()
        if value and len(value) >= 16 and not any(c.isspace() for c in value) and value.isprintable():
            break
        print("That does not look like a key. Nothing saved. Try again (right-click pastes)."
              if value else "Nothing was pasted. Right-click to paste, then press Enter.", file=sys.stderr)
    else:
        print("No key saved. Close this window and start again.", file=sys.stderr)
        return 1
    keystore.put(args.vendor, value)
    print(f"Saved. {args.vendor} key ending ...{value[-4:]} is in {keystore.LABEL}. "
          "Check it with: python -m freefall doctor --ping")
    return 0


# ------------------------------------------------------------------------ main
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="freefall", description="Voice-and-screen computer-use agent (Ctrl+Alt+Speak)")
    p.add_argument("--version", action="version", version=f"freefall {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--config", help="TOML config path")
        sp.add_argument("--key-env", action="append", metavar="VENDOR=ENV",
                        help="read VENDOR's key from env var ENV (e.g. anthropic=MY_CLAUDE_KEY)")
        sp.add_argument("--display", type=int, help="0 = the display you are on: the window in front on Windows, else under the cursor (default); N = Nth display")
        sp.add_argument("--exclude-app", action="append", metavar="BUNDLE_ID", help="hide an app from capture (Windows: a program name, see neverlook)")
        sp.add_argument("--capture-backend", default="auto", choices=["auto", "sck", "mss"])

    r = sub.add_parser("run", help="run the agent loop")
    common(r)
    r.add_argument("--provider", help="vendor:model, e.g. openrouter:google/gemini-3.1-flash-lite")
    r.add_argument("--decider", help="local | openai:gpt-6-luna | structured:<provider> | jev")
    r.add_argument("--text", help="task text")
    r.add_argument("--no-instant", action="store_true",
                   help="send even one-key requests like \"scroll down\" to the model")
    r.add_argument("--voice", action="store_true", help="listen on the microphone")
    r.add_argument("--voice-file", help="use a 16-bit WAV file as the microphone")
    r.add_argument("--stt", help="speech-to-text spec, e.g. openai:gpt-4o-mini-transcribe")
    mode = r.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True, help="print commands, inject nothing (default)")
    mode.add_argument("--live", action="store_true", help="inject real input with CGEvent")
    r.add_argument("--yes-live", action="store_true", help="skip the interactive live-mode confirmation")
    r.add_argument("--speak", action="store_true", help="say the assistant's short lines aloud (Windows voice)")
    r.add_argument("--result-file", help="write a small JSON summary of the run here (used by the floating icon)")
    r.add_argument("--live-session", action="store_true",
                   help="live mode: a realtime model hears the mic and sees the window in front, and acts "
                        "while you speak (started by the bar after its wake word)")
    r.add_argument("--live-audio", default="-",
                   help="live mode's mic: '-' raw PCM16 16 kHz on standard input (the bar), or a WAV file")
    r.add_argument("--live-model", default=None,
                   help="live model, vendor:model (default gemini-live:gemini-4-live, then gemini-3.8-live)")
    r.add_argument("--live-quiet-s", type=float, default=20.0, help="close the live session after this long without speech")
    r.add_argument("--mark", metavar="L,T,R,B", help="area of the screen the user circled, in screen pixels")
    r.add_argument("--confirm-by", choices=["terminal", "voice"], default="terminal",
                   help="who is asked before a risky step: this terminal, or the floating icon by voice")
    r.add_argument("--max-turns", type=int)
    r.add_argument("--fps", type=float)
    r.add_argument("--runs-dir")
    r.add_argument("--no-tap", action="store_true", help="do not install the listen-only input tap")
    r.add_argument("--quiet", action="store_true", help="hide mapped OS events")
    r.set_defaults(func=cmd_run)

    d = sub.add_parser("doctor", help="check permissions, keys and providers")
    common(d)
    d.add_argument("--ping", action="store_true", help="send a tiny request to each provider with a key")
    d.add_argument("--ping-spec", action="append", help="provider spec to ping (repeatable)")
    d.set_defaults(func=cmd_doctor)

    rp = sub.add_parser("replay", help="print a recorded run (JSONL) with its timing table")
    rp.add_argument("run", nargs="?", default="runs", help="run file or runs/ directory (latest)")
    rp.set_defaults(func=cmd_replay)

    b = sub.add_parser("bench", help="measure capture and provider latency, or Live mode vs the planner (bench live)")
    common(b)
    b.add_argument("target", nargs="?", default="capture", choices=["capture", "live"])
    b.add_argument("-n", type=int, default=10)
    b.add_argument("--provider", help="also ping this provider")
    b.add_argument("--provider-n", type=int, default=3)
    lb = b.add_argument_group("bench live (FixtureApp, background mode, scripted WAV request)")
    lb.add_argument("--runs", type=int, default=10)
    lb.add_argument("--modes", default="live,planner", help="comma list: live, planner")
    lb.add_argument("--live-provider", default="gemini-live:gemini-4-live")
    lb.add_argument("--planner", default="gemini-computer-use:gemini-3.5-flash-lite", help="provider for the planner loop")
    lb.add_argument("--decider", help="decider for the safety gate and check (default from config)")
    lb.add_argument("--stt", help="speech-to-text for the planner path")
    lb.add_argument("--freefall", help="path to the freefall binary (default app/build/freefall)")
    lb.add_argument("--fixture", help="path to FixtureApp.app (default app/build/FixtureApp.app)")
    lb.add_argument("--wav", help="request WAV (16-bit mono); default: generated with `say`")
    lb.add_argument("--timeout", type=float, default=40.0, help="seconds per run")
    lb.add_argument("--pause", type=float, default=2.0, help="seconds between runs")
    lb.add_argument("--out-dir", help="logs and results.json (default: a temp dir)")
    lb.add_argument("--json", help="also copy results.json here")
    b.set_defaults(func=cmd_bench)
    serve = sub.add_parser("serve", help="listen for v1 app sessions")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    for key in ("provider", "decider", "stt", "config"):
        serve.add_argument("--" + key)
    serve.add_argument("--runs-dir", help="write a JSONL timing log per app session here (local only)")
    serve.add_argument("--pointer", help="pointer lane for `point` lines: dexter or dexter:ws://host:port/ws")
    serve.set_defaults(func=cmd_serve)
    tp = sub.add_parser("testpad", help="open a blank test window to try live typing in (touches no real documents)")
    tp.add_argument("--seconds", type=float, default=120.0, help="close by itself after this long")
    tp.add_argument("--out", help="file that mirrors what was typed (default ~/.freefall/testpad.txt)")
    tp.add_argument("--focus", action="store_true", help="take the keyboard focus when it opens")
    tp.add_argument("--title", help="window title (a second pad with another title makes a decoy)")
    tp.add_argument("--text", help="text the pad holds when it opens")
    tp.set_defaults(func=cmd_testpad)
    dm = sub.add_parser("demo", help="a 60-90 s recorded demo of five tasks (our own windows only)")
    dm.add_argument("--live", action="store_true", help="really run the five tasks (needs model credit)")
    dm.add_argument("--yes-live", action="store_true")
    dm.add_argument("--stage-check", action="store_true", help="record the stage and one app for 3 s, no model")
    dm.add_argument("--out", help="where to write it (.mp4; a .gif is written next to it)")
    dm.add_argument("--model", help="the planner model (default: your configured one)")
    dm.add_argument("--score", help='the measured score for the end card, e.g. "87 of 102 tasks passed live" '
                                    "(left off when not given: never made up)")
    dm.add_argument("--no-voice", action="store_true", help="no speech track")
    dm.add_argument("--scenes", help="only these scenes, e.g. show-send,inv2sheet,reply (those that passed live twice)")
    dm.add_argument("--film", action="store_true", help="30 fps recording with a camera that follows the work, waits played faster")
    dm.add_argument("--stage", action="store_true", help=argparse.SUPPRESS)
    dm.add_argument("--seconds", type=float, default=300.0, help=argparse.SUPPRESS)
    dm.set_defaults(func=cmd_demo)
    hu = sub.add_parser("hundred", help="the list of 100 everyday tasks, and a board of tiles (PNG or HTML)")
    hu.add_argument("--board", help="write the board to this file (.png or .html)")
    hu.add_argument("--results", help="a showcase scorecard JSON (default: the latest one)")
    hu.add_argument("--no-results", action="store_true", help="show the board as not run yet")
    hu.set_defaults(func=cmd_hundred)
    da = sub.add_parser("demoapp", help="open one practice app (mail, sheet, form, invoice, files, notes, calendar, "
                                        "browser page, chat) "
                                        "with made-up content")
    da.add_argument("--kind", required=True, choices=["mail", "sheet", "form", "invoice", "files", "notes", "calendar", "web",
                                                         "chat"])
    da.add_argument("--data", help="JSON file with what the app shows")
    da.add_argument("--state", help="JSON file the app mirrors its state to")
    da.add_argument("--seconds", type=float, default=180.0, help="close by itself after this long")
    da.add_argument("--focus", action="store_true")
    da.set_defaults(func=cmd_demoapp)
    be = sub.add_parser("opentest", help="score ANY desktop agent on the same tasks with the same exact checks")
    be.add_argument("--agent", help="the agent's name and version, as it should appear in results")
    be.add_argument("--agent-cmd", help='its command line; {task} is replaced by the task, {task_file} by a file')
    be.add_argument("--manual", action="store_true", help="you give each task to the agent yourself")
    be.add_argument("--tasks", help="comma-separated task keys (default: all)")
    be.add_argument("--timeout", type=float, default=240.0, help="seconds allowed per task")
    be.add_argument("--yes", action="store_true", help="skip the start question")
    be.add_argument("--out-dir")
    be.add_argument("--no-bar", action="store_true", help="our own agent without its bar on screen (debugging only)")
    be.set_defaults(func=cmd_opentest)
    lg = sub.add_parser("league", help="pictures of open-test results: a card per agent and the table of all")
    lg.add_argument("summaries", nargs="+", help="*.summary.json files, or folders holding them")
    lg.add_argument("--out-dir", default="league")
    lg.set_defaults(func=cmd_league)
    sw = sub.add_parser("showcase", help="hard many-step tasks across practice apps (exact checks)")
    sw.add_argument("--model", action="append", help="vendor:model to score; repeat to race several")
    sw.add_argument("--tasks", help="comma-separated task keys (default: all)")
    sw.add_argument("--live", action="store_true")
    sw.add_argument("--yes-live", action="store_true", help="skip the live-mode confirmation")
    sw.add_argument("--timeout", type=float, default=240.0, help="seconds allowed per task")
    sw.add_argument("--max-turns", type=int)
    sw.add_argument("--decider")
    sw.add_argument("--out-dir")
    sw.add_argument("--no-bar", action="store_true",
                    help="run without the bar on screen (for debugging only: users always have it, so every "
                         "published number is measured with it)")
    sw.set_defaults(func=cmd_showcase)
    sb = sub.add_parser("showbar", help=argparse.SUPPRESS)       # the bar alone, idle, for --with-bar
    sb.add_argument("--seconds", type=float, default=3600.0)
    sb.set_defaults(func=cmd_showbar)
    sc = sub.add_parser("scorecard", help="score a model on five fixed tasks in our own test windows (exact checks)")
    sc.add_argument("--model", action="append", help="vendor:model to score; repeat to race several")
    sc.add_argument("--tasks", help="comma list of: type, switch, replace, append, read (default all)")
    sc.add_argument("--live", action="store_true", help="really run: moves the mouse and types into the test windows")
    sc.add_argument("--yes-live", action="store_true", help="skip the live-mode confirmation")
    sc.add_argument("--timeout", type=float, default=150.0, help="seconds allowed per task")
    sc.add_argument("--max-turns", type=int)
    sc.add_argument("--decider")
    sc.add_argument("--out-dir", help="where results and logs go (default ~/.freefall/scorecard)")
    sc.set_defaults(func=cmd_scorecard)

    stp = sub.add_parser("selftest", help="prove the chain on this PC: voice file -> wake word -> command (no mic, no sound)")
    stp.add_argument("--live", action="store_true", help="also do the command in our own test window and check it")
    stp.add_argument("--yes-live", action="store_true", help="skip the typed confirmation for --live")
    stp.add_argument("--word", help="which of your wake words to test (default: the first)")
    stp.add_argument("--model", help="model for the --live step (default: your configured one)")
    stp.add_argument("--record", help="with --live: save a GIF of the test window alone (e.g. selftest.gif)")
    stp.set_defaults(func=cmd_selftest)
    sc2 = sub.add_parser("shortcut", help="put a Ctrl+Alt+Speak shortcut on the Desktop and in the Start menu")
    sc2.add_argument("--live", action="store_true", help="the shortcut's icon really acts (default: practice mode)")
    sc2.add_argument("--remove", action="store_true")
    sc2.add_argument("--startup", action="store_true", help="also open the icon each time Windows starts")
    sc2.set_defaults(func=cmd_shortcut)
    mk = sub.add_parser("mark", help="circle or tap something on screen; your next spoken task is about it")
    mk.add_argument("--seconds", type=float, default=20.0, help="give up after this long")
    mk.set_defaults(func=cmd_mark)
    ob = sub.add_parser("orb", help="the floating icon: shows listening / heard / working, tap to pause or stop")
    ob.add_argument("--live", action="store_true", help="really do spoken commands (default: practice mode)")
    ob.add_argument("--asleep", action="store_true", help="start with the microphone closed")
    ob.add_argument("--mic", help="microphone number or name")
    ob.add_argument("--no-voice", action="store_true", help="do not talk back: answers are only shown next to the dot")
    ob.add_argument("--mic-file", help="play this sound file once in place of the microphone (for trying it silently)")
    ob.add_argument("--live-mode", action="store_true",
                    help="after the wake word, a realtime model hears the rest and acts while you speak "
                         "(nothing is sent to it before the wake word)")
    ob.add_argument("--live-model", help="live model, vendor:model (default gemini-live:gemini-4-live)")
    ob.add_argument("--demo", action="store_true", help="only show the icon cycling through its states")
    ob.add_argument("--seconds", type=float, help="demo: how long")
    ob.set_defaults(func=cmd_orb)
    st = sub.add_parser("settings", help="action speed, standing instructions, voice")
    st.add_argument("action", nargs="?", choices=["show", "set"], default="show")
    st.add_argument("key", nargs="?")
    st.add_argument("value", nargs="?")
    st.set_defaults(func=cmd_settings)
    nl = sub.add_parser("neverlook", help="apps the agent may never see or touch (painted over in screenshots)")
    nl.add_argument("action", choices=["add", "remove", "list"])
    nl.add_argument("apps", nargs="*", help="program names, e.g. whatsapp telegram")
    nl.set_defaults(func=cmd_neverlook)
    wk = sub.add_parser("wake", help="your own wake word (chotu, mama, ...), heard on this PC only")
    wk.add_argument("action", choices=["setup", "add", "remove", "list", "teach", "listen", "test"])
    wk.add_argument("words", nargs="*", help="the word(s); for test: WAV files")
    wk.add_argument("--language", help="language you speak to it in: en, hi, te, ... (default en)")
    wk.add_argument("--model", help="speech model size: tiny, base (default) or small")
    wk.add_argument("--times", type=int, default=5, help="teach: how many times to say the word")
    wk.add_argument("--seconds", type=float, help="listen: stop after this long")
    wk.add_argument("--mic", help="microphone number or name (default: the Windows default)")
    wk.add_argument("--show-all", action="store_true", help="listen: also print speech that was ignored")
    wk.add_argument("--run", action="store_true", help="listen: plan each command in practice mode (clicks nothing)")
    wk.add_argument("--live", action="store_true", help="listen: really do each command (moves mouse and keyboard)")
    wk.set_defaults(func=cmd_wake)
    vo = sub.add_parser("voice", help="the voice it talks back in: a natural one on this PC, or Windows'")
    vo.add_argument("action", choices=["setup", "list", "use", "try"])
    vo.add_argument("words", nargs="*", help="use: a voice name (af_heart, bm_george, hf_alpha, windows, off); try: text")
    vo.add_argument("--speed", type=float, help="use: 0.6 to 1.6 (default 1.0)")
    vo.add_argument("--out", help="try: where to write the WAV file")
    vo.set_defaults(func=cmd_voice)
    k = sub.add_parser("key", help="save or remove an API key in Windows Credential Manager")
    k.add_argument("action", choices=["set", "remove", "status"])
    k.add_argument("vendor", choices=KEY_VENDORS)
    k.set_defaults(func=cmd_key)
    mcp = sub.add_parser("mcp", help="expose local brain tools over stdio or HTTP")
    mcp.add_argument("--http", metavar="127.0.0.1:8766")
    mcp.set_defaults(func=cmd_mcp)
    return p


def serve_notes(cfg: Config) -> list[str]:
    """Adjust cfg for an unattended brain and say what changed, in plain words."""
    notes = []
    if not _vendor_has_key(cfg, cfg.decider):
        fallback = fallback_decider(cfg)
        what = "the offline 'local' checker" if fallback == "local" else f"your model ({fallback})"
        notes.append(f"safety checker {cfg.decider} has no key, using {what}")
        cfg.decider = fallback
    if not _vendor_has_key(cfg, cfg.provider):
        vendor, _ = split_spec(cfg.provider)
        env = KEY_ENV_FOR.get(vendor, f"a {vendor} key")
        where = (f"python -m freefall key set {vendor}" if sys.platform == "win32"
                 else "Freefall.app > Settings > Models")
        notes.append(f"model {cfg.provider} needs {env}, which is not set: tasks will fail until you add it "
                     f"({where}) or pick another model")
    return notes


def cmd_serve(args):
    from .server import serve

    cfg = _config_from_args(args)
    if getattr(args, "runs_dir", None):
        cfg.log_sessions = True
    for note in serve_notes(cfg):
        print(f"note: {note}", flush=True)
    if cfg.pointer:
        from .point import PointerError, pointer_url

        try:
            print(f"pointer lane: {cfg.pointer} at {pointer_url(cfg.pointer, cfg)} "
                  "(used only by clients with a target app)", flush=True)
        except PointerError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    print(f"brain listening on ws://{args.host}:{args.port}/v1/session "
          f"(provider={cfg.provider} decider={cfg.decider})", flush=True)
    try:
        asyncio.run(serve(args.host, args.port, cfg))
    except OSError as exc:
        if exc.errno == 48:  # EADDRINUSE on macOS
            print(f"error: port {args.port} is already in use. Another brain may be running "
                  f"(check with: lsof -i :{args.port}), or pass --port.", file=sys.stderr)
            return 2
        raise
    except KeyboardInterrupt:
        return 0


def cmd_mcp(args):
    from .mcp import run
    run(args.http)


WINDOWLESS = "CTRL_ALT_SPEAK_WINDOWLESS"


def windowless_safe() -> None:
    """Started without a console (pythonw: the Desktop shortcut, tasks the icon starts)
    there is nowhere to print, and Python leaves the outputs empty. Printing then
    crashed every task the icon started. Give them somewhere harmless to go."""
    import os

    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115
            os.environ[WINDOWLESS] = "1"  # tasks we start then keep their own output in a log file


def main(argv: list[str] | None = None) -> int:
    windowless_safe()
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
