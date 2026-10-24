import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .core import InputError, UnresolvedError, apply, load_plan, plan


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Rehome UTF8 local playlists using a reviewable, hash-bound plan."
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("plan")
    prepare.add_argument("playlist", type=Path)
    prepare.add_argument("--library", type=Path, required=True)
    prepare.add_argument("-o", "--output", type=Path, required=True)
    prepare.add_argument("--min-suffix", type=int, default=2)
    prepare.add_argument("--fold-case", action="store_true")
    prepare.add_argument("--normalize-unicode", action="store_true")
    prepare.add_argument(
        "--map",
        action="append",
        default=[],
        help="explicit best candidate as physical-line=relative/path",
    )
    execute = sub.add_parser("apply")
    execute.add_argument("plan", type=Path)
    execute.add_argument("-o", "--output", type=Path, required=True)
    for child in [prepare, execute]:
        child.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            choices = {}
            for value in args.map:
                try:
                    line, path = value.split("=", 1)
                    line = int(line)
                except ValueError as exc:
                    raise InputError("--map must use physical-line=relative/path") from exc
                if line in choices:
                    raise InputError("duplicate explicit mapping")
                choices[line] = path
            data = plan(
                args.playlist,
                args.library,
                min_suffix=args.min_suffix,
                fold_case=args.fold_case,
                normalize_unicode=args.normalize_unicode,
                choices=choices,
            )
            encoded = json.dumps(data, ensure_ascii=True, indent=2) + "\n"
            if len(encoded.encode("utf-8")) > 32 * 1024 * 1024:
                raise InputError("generated plan exceeds 32 MiB; narrow the playlist/library")
            with args.output.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(encoded)
            counts = {
                status: sum(x["status"] == status for x in data["entries"])
                for status in ["matched", "missing", "ambiguous", "remote"]
            }
            report = {"schema": 1, "ok": data["ready"], "counts": counts, "plan_written": True}
        else:
            report = apply(load_plan(args.plan), args.output)
        if args.json:
            print(json.dumps(report, ensure_ascii=True, sort_keys=True))
        else:
            print("READY" if report["ok"] else "REVIEW NEEDED")
            print(json.dumps(report.get("counts", report), ensure_ascii=True, sort_keys=True))
        return 0 if report["ok"] else 1
    except UnresolvedError as exc:
        code, error = 1, str(exc)
    except (InputError, OSError, UnicodeError) as exc:
        code, error = 2, str(exc)
    if args.json:
        print(json.dumps({"ok": False, "error": error}, ensure_ascii=True))
    else:
        print(f"m3u-rehome: {error!r}", file=sys.stderr)
    return code
