"""Shared, lightweight argument parsing for source and installed CLI entries."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys
import tomllib

from .config import AppConfig
from .i18n import DEFAULT_LANGUAGE, resolve_language, set_language, t

_JOB_PRESETS = {"low": 6, "standard": 24, "high": 48}
_FORMAT_GROUPS = {"pdf": (".pdf",), "ppt": (".ppt", ".pptx"),
                  "powerpoint": (".ppt", ".pptx"), "word": (".doc", ".docx")}


def _option_value(arguments: list[str], name: str) -> str | None:
    value = None
    for index, argument in enumerate(arguments):
        if argument.startswith(name + "="):
            value = argument.split("=", 1)[1]
        elif argument == name and index + 1 < len(arguments):
            value = arguments[index + 1]
    return value


def _select_language(arguments: list[str]) -> None:
    requested = _option_value(arguments, "--lang")
    if requested is None:
        config = _option_value(arguments, "--config")
        requested = AppConfig.load(Path(config).expanduser() if config else None).language
    set_language(resolve_language(requested) or DEFAULT_LANGUAGE)


def _jobs(value: str) -> int:
    preset = _JOB_PRESETS.get(value.strip().casefold())
    if preset is not None:
        return preset
    try:
        count = int(value)
        if 1 <= count <= 64:
            return count
    except ValueError:
        pass
    raise argparse.ArgumentTypeError(t("cli.jobs_invalid"))


def _course_ids(value: str) -> str:
    values = re.split(r"[,，]", value)
    selected: list[str] = []
    for item in values:
        identifier = item.strip()
        if not re.fullmatch(r"[0-9]{1,12}", identifier) or int(identifier) <= 0:
            raise argparse.ArgumentTypeError(t("cli.course_invalid"))
        if identifier not in selected:
            selected.append(identifier)
    return ",".join(selected)


def _formats(value: str) -> list[str]:
    formats: list[str] = []
    for item in re.split(r"[,，]", value):
        token = item.strip().casefold()
        if not re.fullmatch(r"\.?[a-z0-9]+", token):
            raise argparse.ArgumentTypeError(t("cli.types_invalid"))
        choices = _FORMAT_GROUPS.get(token, (token if token.startswith(".") else "." + token,))
        for extension in choices:
            if extension not in formats:
                formats.append(extension)
    return formats


def _keywords(value: str) -> list[str]:
    words = [item.strip() for item in re.split(r"[,，]", value) if item.strip()]
    if not words:
        raise argparse.ArgumentTypeError(t("cli.keywords_invalid"))
    return words


def _output(value: str) -> str:
    try:
        if not value.strip():
            raise ValueError()
        path = Path(value).expanduser()
        if path.is_file():
            raise ValueError()
        path.resolve()
    except (OSError, ValueError, RuntimeError):
        raise argparse.ArgumentTypeError(t("cli.output_invalid")) from None
    return str(path)


def _config_path(value: str) -> Path:
    try:
        path = Path(value).expanduser().resolve()
        with path.open("rb") as stream:
            tomllib.load(stream)
    except (OSError, ValueError, RuntimeError):
        raise argparse.ArgumentTypeError(t("cli.config_invalid", path=value)) from None
    return path


def _discovery(value: str) -> str:
    parts = value.split("-")
    if (len(parts) != 2 or not all(re.fullmatch(r"[0-9]{1,12}", item) for item in parts)
            or not 0 < int(parts[0]) <= int(parts[1])):
        raise argparse.ArgumentTypeError(t("cli.range_invalid"))
    return value


def parse_arguments(arguments: list[str]) -> argparse.Namespace:
    """Validate explicit overrides without importing authentication or any UI."""
    _select_language(arguments)
    parser = argparse.ArgumentParser(description=t("cli.description"), epilog=t("cli.examples"),
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser._positionals.title = t("cli.arguments")
    parser._optionals.title = t("cli.options")
    parser.add_argument("course_id", nargs="?", type=_course_ids, metavar="COURSE_ID", help=t("cli.course_help"))
    parser.add_argument("--courses", dest="course_ids", type=_course_ids, metavar="ID,ID", help=t("cli.courses_help"))
    parser.add_argument("--jobs", "--workers", dest="workers", type=_jobs, metavar="N|PRESET", help=t("cli.jobs_help"))
    parser.add_argument("--types", dest="file_extensions", type=_formats, metavar="TYPES", help=t("cli.types_help"))
    names = parser.add_mutually_exclusive_group()
    names.add_argument("--keywords", dest="file_keywords", type=_keywords, metavar="WORDS", help=t("cli.keywords_help"))
    names.add_argument("--all-names", dest="file_keywords", action="store_const", const=[], help=t("cli.all_names_help"))
    parser.add_argument("--output", "-o", dest="save_dir", type=_output, metavar="DIR", help=t("cli.output_help"))
    parser.add_argument("--config", dest="config_path", type=_config_path, metavar="FILE", help=t("cli.config_help"))
    parser.add_argument("--show-config", action="store_true", help=t("cli.show_config_help"))
    parser.add_argument("--yes", dest="assume_yes", action="store_true", help=t("cli.yes_help"))
    parser.add_argument("--browser", choices=("auto", "edge", "chrome", "firefox"), help=t("cli.browser_help"))
    parser.add_argument("--lang", default="", metavar="zh|en", help=t("cli.lang_help"))
    parser.add_argument("--index", dest="study_root", nargs="?", const=".", metavar="DIR", help=t("cli.index_help"))
    parser.add_argument("--discover", dest="discover_range", type=_discovery, help=argparse.SUPPRESS)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--tui", dest="tui", action="store_true", help=t("cli.tui_help"))
    mode.add_argument("--plain", dest="tui", action="store_false", help=t("cli.plain_help"))
    parser.set_defaults(tui=None, file_keywords=None)
    args = parser.parse_args(arguments)
    if args.course_id is not None and args.course_ids is not None:
        parser.error(t("cli.course_conflict"))
    args.course_id = args.course_ids or args.course_id
    del args.course_ids
    if args.discover_range is not None and args.course_id is not None:
        parser.error(t("cli.discovery_conflict"))
    if args.browser == "auto":
        args.browser = ""
    return args


def main(argv: list[str] | None = None) -> int:
    """Parse all CLI entries; preserve the dedicated GUI argument namespace."""
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                try:
                    stream.reconfigure(encoding="utf-8")
                except (OSError, ValueError):
                    pass
    arguments = list(sys.argv[1:] if argv is None else argv)
    if "--gui" in arguments:
        from .gui.__main__ import main as desktop_main

        return desktop_main([argument for argument in arguments if argument != "--gui"])
    args = parse_arguments(arguments)
    from .__main__ import main as run_workflow

    result = run_workflow(**vars(args))
    return 0 if result is None else int(result)
