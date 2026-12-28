#!/usr/bin/env python3
"""The demo of mobile voice input and read-aloud (#269), surface ``lib``.

Walks the acceptance criteria in order against the checkout:

* AC-3 also reads the real ``AndroidManifest.xml`` and the Kotlin permission
  request path: RECORD_AUDIO and the recognition/TTS queries, requested only
  inside ``startDictation`` and never by ``MainActivity``.
* AC-9 checks the injected Dart seam declarations and ``voice_test.dart``,
  then the combined Flutter run including that suite.
* AC-10 reads the pubspec dependency sets, the Gradle build file, the server
  tree and the manifest permissions.
* AC-1..AC-8 run ``mobile/test/voice_demo_test.dart`` through ``flutter test``
  at the ``lib`` seam (the real app over the four ``cortex/voice/*`` channels)
  and check each criterion is named and the suite exits 0.

    python3 tests/app/demo/mobile-voice.py [--root DIR] [--out PATH]
                                           [--transcript-label TEXT]

A demo, not a test: it exits 0 only when every criterion holds; the transcript
at ``--out`` is its by-product. Plain Python 3, stdlib only.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ANDROID = "{http://schemas.android.com/apk/res/android}"

#: The repo root: tests/app/demo/mobile-voice.py -> the checkout.
DEFAULT_ROOT = Path(__file__).resolve().parents[3]

#: Outside git, next to the other demo transcripts.
DEFAULT_OUT = Path.home() / ".local/state/agentic-workflow/demos/mobile-voice/run.txt"

FLUTTER_COMMAND = [
    "flutter",
    "test",
    "test/voice_demo_test.dart",
    "test/voice_test.dart",
    "--reporter",
    "expanded",
    # The expanded reporter samples one current test across parallel shards;
    # running the two files in one shard keeps every AC line in the output.
    "--concurrency=1",
]

OUTPUT_TAIL = 6000

# Voice added no package; mobile-notifications (#249) added the two push plugins.
EXPECTED_DEPENDENCIES = {
    "flutter_riverpod",
    "flutter_secure_storage",
    "http",
    "shared_preferences",
    "url_launcher",
    "flutter_local_notifications",
    "unifiedpush",
}
EXPECTED_DEV_DEPENDENCIES = {"flutter_lints"}
EXPECTED_PERMISSIONS = {
    "android.permission.INTERNET",
    "android.permission.RECORD_AUDIO",
    "android.permission.POST_NOTIFICATIONS",
}
SERVER_VOICE_WORD = re.compile(r"\b(?:speech|tts|voice|text_to_speech)\b", re.IGNORECASE)

#: What each step shows, printed as ``AC-<n> — <what the step shows> — ok|FAILED``.
STEP_TEXT = {
    1: "dictation flows partial and final text into the composer and only Send sends once",
    2: "manual edit cancels dictation, failure restores the draft, streaming keeps Send gated",
    3: "denied permission, missing recognizer and unsupported locale show notices and "
    "leave the composer usable",
    4: "the device locale picks Italian or English and falls back English then Italian",
    5: "read aloud appears only on complete turns with answer text and never plays on its own",
    6: "Read aloud speaks plain text, Stop silences it, one at a time, and voice modes "
    "exclude each other",
    7: "missing TTS engine or unsupported language shows a notice and never speaks",
    8: "voice controls are 48 dp, labelled and fit at 320 dp text scale 2.0",
    9: "the voice seams are injected, the channel contract holds and the Dart suite passes",
    10: "there is no server voice route, no new Dart dependency and no extra permission",
}


class Transcript:
    """The run log, flushed after every line so a crash keeps what happened."""

    def __init__(self, path: Path, header: list[str]) -> None:
        self.path = path
        self.lines: list[str] = list(header)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.flush()

    def add(self, line: str = "") -> None:
        self.lines.append(line)
        self.flush()

    def add_output(self, text: str) -> None:
        for line in text.splitlines():
            self.lines.append(line)
        self.flush()

    def flush(self) -> None:
        self.path.write_text("\n".join(self.lines) + "\n", encoding="utf-8")


def ac_line(criterion: int, outcome: str, detail: str = "") -> str:
    line = f"AC-{criterion} — {STEP_TEXT[criterion]} — {outcome}"
    if detail:
        line += f": {detail}"
    return line


def emit(transcript: Transcript, line: str) -> None:
    print(line, flush=True)
    transcript.add(line)


# ─── Python-side checks: manifest, permission path, seams and deps ──────────


def _brace_block(source: str, opening: int) -> str | None:
    depth = 0
    for index in range(opening, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[opening + 1 : index]
    return None


def _kotlin_function(source: str, name: str) -> str | None:
    match = re.search(rf"\bfun\s+{re.escape(name)}\s*\(", source)
    if match is None:
        return None
    opening = source.find("{", match.end())
    if opening < 0:
        return None
    return _brace_block(source, opening)


def voice_manifest_and_permission_problems(root: Path) -> list[str]:
    """Every way the manifest and Kotlin permission path fail AC-3."""
    problems: list[str] = []
    manifest_path = root / "mobile/android/app/src/main/AndroidManifest.xml"
    bridge_path = (
        root
        / "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/VoiceBridge.kt"
    )
    activity_path = (
        root
        / "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt"
    )

    if not manifest_path.is_file():
        problems.append(f"missing {manifest_path}")
    else:
        manifest = ET.parse(manifest_path).getroot()
        permissions = {
            node.get(f"{ANDROID}name") for node in manifest.findall("uses-permission")
        }
        if "android.permission.RECORD_AUDIO" not in permissions:
            problems.append("manifest does not declare android.permission.RECORD_AUDIO")
        actions: set[str] = set()
        queries = manifest.find("queries")
        if queries is not None:
            for intent in queries.findall("intent"):
                for action in intent.findall("action"):
                    name = action.get(f"{ANDROID}name")
                    if name:
                        actions.add(name)
        for action in (
            "android.speech.RecognitionService",
            "android.intent.action.TTS_SERVICE",
        ):
            if action not in actions:
                problems.append(f"manifest <queries> lacks {action}")

    if not bridge_path.is_file():
        problems.append(f"missing {bridge_path}")
    else:
        bridge = bridge_path.read_text(encoding="utf-8")
        calls = bridge.count("requestPermissions")
        if calls != 1:
            problems.append(
                f"VoiceBridge.kt asks requestPermissions {calls} times, expected 1"
            )
        body = _kotlin_function(bridge, "startDictation")
        if body is None:
            problems.append("VoiceBridge.kt has no startDictation function")
        elif not re.search(
            r"requestPermissions\s*\(\s*arrayOf\(\s*Manifest\.permission\.RECORD_AUDIO",
            body,
            re.DOTALL,
        ):
            problems.append("VoiceBridge.kt does not request RECORD_AUDIO inside startDictation")

    if not activity_path.is_file():
        problems.append(f"missing {activity_path}")
    else:
        activity = activity_path.read_text(encoding="utf-8")
        if re.search(r"(?<![A-Za-z])requestPermissions", activity):
            problems.append("MainActivity.kt requests a runtime permission itself")
    return problems


def seam_problems(root: Path) -> list[str]:
    """Every way the injected voice seams fail AC-9."""
    problems: list[str] = []
    voice_path = root / "mobile/lib/src/platform/voice.dart"
    providers_path = root / "mobile/lib/src/state/providers.dart"
    test_path = root / "mobile/test/voice_test.dart"

    if not voice_path.is_file():
        problems.append(f"missing {voice_path}")
    else:
        voice = voice_path.read_text(encoding="utf-8")
        for declaration in (
            "abstract interface class VoiceRecognizer",
            "abstract interface class Speaker",
        ):
            if declaration not in voice:
                problems.append(f"voice.dart does not declare {declaration!r}")

    if not providers_path.is_file():
        problems.append(f"missing {providers_path}")
    else:
        providers = providers_path.read_text(encoding="utf-8")
        for name in ("voiceRecognizerProvider", "speakerProvider"):
            if not re.search(rf"\b{re.escape(name)}\s*=", providers):
                problems.append(f"providers.dart does not declare {name}")

    if not test_path.is_file():
        problems.append(f"missing {test_path}")
    return problems


def _pubspec_dependencies(path: Path) -> tuple[set[str], set[str]]:
    sections: dict[str, set[str]] = {"dependencies": set(), "dev_dependencies": set()}
    current: str | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not line[0].isspace():
            key = stripped.split(":", 1)[0].strip()
            current = key if key in sections else None
            continue
        if current is None:
            continue
        match = re.match(r"^  ([A-Za-z0-9_]+)\s*:", line)
        if match is not None:
            sections[current].add(match.group(1))
    return sections["dependencies"], sections["dev_dependencies"]


def scaffold_problems(root: Path) -> list[str]:
    """Every way the dependencies, server tree or permission set fail AC-10."""
    problems: list[str] = []
    pubspec_path = root / "mobile/pubspec.yaml"
    gradle_path = root / "mobile/android/app/build.gradle.kts"
    server = root / "src/cortex"
    manifest_path = root / "mobile/android/app/src/main/AndroidManifest.xml"

    if not pubspec_path.is_file():
        problems.append(f"missing {pubspec_path}")
    else:
        deps, dev_deps = _pubspec_dependencies(pubspec_path)
        names = deps - {"flutter"}
        if names != EXPECTED_DEPENDENCIES:
            problems.append("mobile dependencies are " + (", ".join(sorted(names)) or "none"))
        dev_names = dev_deps - {"flutter_test"}
        if dev_names != EXPECTED_DEV_DEPENDENCIES:
            problems.append(
                "mobile dev dependencies are " + (", ".join(sorted(dev_names)) or "none")
            )

    if not gradle_path.is_file():
        problems.append(f"missing {gradle_path}")
    else:
        gradle = gradle_path.read_text(encoding="utf-8")
        if re.search(r"^\s*implementation\s*\(", gradle, re.MULTILINE):
            problems.append("build.gradle.kts adds a Gradle implementation dependency")

    if not server.is_dir():
        problems.append(f"missing {server}")
    else:
        offenders: list[str] = []
        for path in sorted(server.rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            match = SERVER_VOICE_WORD.search(text)
            if match is not None:
                offenders.append(f"{path.relative_to(root)}:{match.group(0)}")
        if offenders:
            problems.append("server voice words: " + ", ".join(offenders[:5]))

    if not manifest_path.is_file():
        problems.append(f"missing {manifest_path}")
    else:
        manifest = ET.parse(manifest_path).getroot()
        permissions = [
            node.get(f"{ANDROID}name") for node in manifest.findall("uses-permission")
        ]
        if len(permissions) != 3 or set(permissions) != EXPECTED_PERMISSIONS:
            problems.append(
                "manifest permissions are "
                + (", ".join(str(name) for name in permissions) or "none")
            )
    return problems


# ─── The Flutter demo run ───────────────────────────────────────────────────


def run_flutter_test(root: Path, transcript: Transcript) -> tuple[str, int | None]:
    """Run the demo and feature suites; return output and exit code."""
    mobile = root / "mobile"
    if not mobile.is_dir():
        raise RuntimeError(f"{mobile} does not exist; pass --root with the repo checkout")
    transcript.add("")
    transcript.add("$ " + " ".join(FLUTTER_COMMAND))
    transcript.add(f"cwd: {mobile}")
    try:
        completed = subprocess.run(
            FLUTTER_COMMAND,
            cwd=str(mobile),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError:
        message = "error: `flutter` is not on PATH; install Flutter to run the demo"
        print(message, flush=True)
        transcript.add(message)
        return "", None

    output = completed.stdout or ""
    if len(output) > OUTPUT_TAIL:
        transcript.add(f"--- output (last {OUTPUT_TAIL} of {len(output)} chars) ---")
        transcript.add_output(output[-OUTPUT_TAIL:])
    else:
        transcript.add("--- output ---")
        transcript.add_output(output)
    transcript.add(f"exit: {completed.returncode}")
    return output, completed.returncode


def names_criterion(output: str, criterion: int) -> bool:
    needle = f"AC-{criterion} —"
    return any(needle in line for line in output.splitlines())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Demo of mobile voice input and read-aloud (#269) on the lib surface.",
    )
    parser.add_argument(
        "--root",
        default=str(DEFAULT_ROOT),
        help="the checkout to drive (default: the repo root)",
    )
    parser.add_argument(
        "--out",
        default=str(DEFAULT_OUT),
        help="where the transcript is written",
    )
    parser.add_argument(
        "--transcript-label",
        default="",
        help="an optional label recorded in the transcript header",
    )
    args = parser.parse_args(argv)

    root = Path(args.root).expanduser().resolve()
    out = Path(args.out).expanduser().resolve()
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    header = [
        "demo mobile-voice — voice input and read-aloud on the mobile lib surface (#269)"
    ]
    if args.transcript_label:
        header.append(f"label: {args.transcript_label}")
    header.append(f"root: {root}")
    header.append(f"utc: {started}")
    transcript = Transcript(out, header)

    failed: list[str] = []
    try:
        # Python-side checks read the files the Flutter suite cannot.
        transcript.add("")
        transcript.add("$ check AC-3 manifest RECORD_AUDIO, queries and permission path")
        ac3_problems = voice_manifest_and_permission_problems(root)
        transcript.add("ok" if not ac3_problems else "; ".join(ac3_problems))

        transcript.add("")
        transcript.add("$ check AC-9 voice seam declarations and voice_test.dart")
        ac9_seams = seam_problems(root)
        transcript.add("ok" if not ac9_seams else "; ".join(ac9_seams))

        transcript.add("")
        transcript.add("$ check AC-10 dependencies, server tree and manifest permissions")
        ac10_problems = scaffold_problems(root)
        transcript.add("ok" if not ac10_problems else "; ".join(ac10_problems))

        output, returncode = run_flutter_test(root, transcript)

        for criterion in range(1, 11):
            details: list[str] = []
            ok = True
            if criterion <= 8:
                named = names_criterion(output, criterion)
                if returncode is None:
                    ok = False
                    details.append("`flutter` is not on PATH")
                elif returncode != 0:
                    ok = False
                    details.append(f"flutter test exited {returncode}")
                if not named:
                    ok = False
                    details.append(f"the output does not name AC-{criterion}")
                if criterion == 3 and ac3_problems:
                    ok = False
                    details.append("; ".join(ac3_problems))
            elif criterion == 9:
                if returncode is None:
                    ok = False
                    details.append("`flutter` is not on PATH")
                elif returncode != 0:
                    ok = False
                    details.append(f"flutter test exited {returncode}")
                if "test/voice_test.dart" not in FLUTTER_COMMAND:
                    ok = False
                    details.append("the flutter command omitted test/voice_test.dart")
                if ac9_seams:
                    ok = False
                    details.append("; ".join(ac9_seams))
            else:
                if ac10_problems:
                    ok = False
                    details.append("; ".join(ac10_problems))

            if ok:
                emit(transcript, ac_line(criterion, "ok"))
            else:
                failed.append(f"AC-{criterion}")
                emit(transcript, ac_line(criterion, "FAILED", "; ".join(details)))

        if failed:
            emit(transcript, f"failed: {', '.join(failed)}")
            transcript.add("exit: 1")
            return 1
        transcript.add("exit: 0")
        return 0
    except Exception as exc:  # noqa: BLE001 - a demo never exits 0 on an exception
        message = f"error: {type(exc).__name__}: {exc}"
        print(message, flush=True)
        transcript.add(message)
        transcript.add("exit: 1")
        return 1


if __name__ == "__main__":
    sys.exit(main())
