"""``evo-activity``: scaffold and run an activity service.

- ``evo-activity init NAME``: write a sample project in the new directory NAME.
- ``evo-activity check``: load the activity class and check ``manifest.json`` against it.
- ``evo-activity config-schema``: print the ``config_schema`` the class returns, for the manifest.
- ``evo-activity serve``: check as above, then serve the routes the frontend bundle calls.

Run them from the project directory. The activity class is ``--app MODULE[:CLASS]``, by default
the one ``AbstractActivity`` subclass of ``activity.py``.
"""

from __future__ import annotations

import argparse
import importlib
import inspect
import json
import logging
import os
import re
import sys
from collections.abc import Sequence
from importlib import resources
from pathlib import Path
from typing import Any

from . import __version__
from .activity import AbstractActivity
from .client import LmsClient
from .errors import ActivitySdkError, MissingHookError
from .manifest import (
    MANIFEST_FILE,
    TYPE_KEY_MAX_LENGTH,
    ManifestError,
    check_activity_matches,
    load_manifest,
    validate_manifest,
)
from .service import DEFAULT_SESSION_TTL_SECONDS, ActivityService, make_server

DEFAULT_APP = "activity"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000

ENV_APP = "EVO_ACTIVITY_APP"
ENV_HOST = "EVO_ACTIVITY_HOST"
ENV_PORT = "EVO_ACTIVITY_PORT"
ENV_CORS_ORIGINS = "EVO_ACTIVITY_CORS_ORIGINS"
ENV_SESSION_TTL = "EVO_ACTIVITY_SESSION_TTL_SECONDS"

# Template file -> file written in the new project. Templates are not named after their target
# so the package never ships a stray activity.py or a dotfile the build would drop.
TEMPLATE_FILES: dict[str, str] = {
    "activity.py.tmpl": "activity.py",
    "manifest.json.tmpl": "manifest.json",
    "requirements.txt.tmpl": "requirements.txt",
    "Dockerfile.tmpl": "Dockerfile",
    "dockerignore.tmpl": ".dockerignore",
    "gitignore.tmpl": ".gitignore",
    "env.example.tmpl": ".env.example",
    "README.md.tmpl": "README.md",
}

logger = logging.getLogger("evo_lms_activity_sdk.cli")


class CliError(Exception):
    """A problem the user fixes; printed without a traceback, exit status 2."""


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        return int(args.run(args) or 0)
    except (CliError, ActivitySdkError) as exc:
        print(f"evo-activity: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="evo-activity", description="Scaffold and run an EVO LMS activity service."
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    init = commands.add_parser("init", help="write a sample project in a new directory")
    init.add_argument("name", help="directory to create, such as demo")
    init.add_argument("--type-key", help="type_key of the manifest; default from NAME")
    init.set_defaults(run=_init)

    def project_options(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--app",
            default=os.environ.get(ENV_APP, DEFAULT_APP),
            help=f"activity class as MODULE[:CLASS] (env {ENV_APP}, default {DEFAULT_APP})",
        )
        command.add_argument(
            "--manifest", default=MANIFEST_FILE, help=f"manifest path (default {MANIFEST_FILE})"
        )

    check = commands.add_parser("check", help="check manifest.json against the activity class")
    project_options(check)
    check.set_defaults(run=_check)

    schema = commands.add_parser("config-schema", help="print the class's config_schema as JSON")
    project_options(schema)
    schema.set_defaults(run=_config_schema)

    serve = commands.add_parser("serve", help="check the project, then serve its HTTP routes")
    project_options(serve)
    serve.add_argument(
        "--host",
        default=os.environ.get(ENV_HOST, DEFAULT_HOST),
        help=f"address to listen on (env {ENV_HOST}, default {DEFAULT_HOST})",
    )
    serve.add_argument(
        "--port",
        type=int,
        default=None,
        help=f"port to listen on (env {ENV_PORT}, default {DEFAULT_PORT})",
    )
    serve.add_argument(
        "--cors-origin",
        action="append",
        default=None,
        help=f"origin of the frontend bundle, repeatable, * for any (env {ENV_CORS_ORIGINS})",
    )
    serve.set_defaults(run=_serve)
    return parser


# --- init -------------------------------------------------------------------------------------


def _init(args: argparse.Namespace) -> int:
    target = Path(args.name)
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise CliError(f"{target} already exists and is not an empty directory")
    type_key = args.type_key or type_key_from_name(target.name)
    try:
        validate_manifest(_sample_manifest_fields(type_key))
    except ManifestError as exc:
        raise CliError(f"type_key {type_key!r}: {'; '.join(exc.problems)}") from None
    values = {"name": target.name, "type_key": type_key}
    templates = resources.files("evo_lms_activity_sdk").joinpath("templates", "project")
    target.mkdir(parents=True, exist_ok=True)
    for template, out in TEMPLATE_FILES.items():
        text = templates.joinpath(template).read_text(encoding="utf-8")
        for key, value in values.items():
            if out.endswith(".json"):
                value = json.dumps(value, ensure_ascii=False)[1:-1]
            text = text.replace("{{" + key + "}}", value)
        (target / out).write_text(text, encoding="utf-8")
    print(f"Created {target}/ (type_key {type_key}). Next:")
    print(f"  cd {target}")
    print("  export EVO_LMS_BASE_URL=... EVO_LMS_CLIENT_ID=... EVO_LMS_CLIENT_SECRET=...")
    print("  evo-activity serve")
    return 0


def type_key_from_name(name: str) -> str:
    """``My-Quiz 2`` gives ``my_quiz_2``: lower case, a-z 0-9 _, starts with a letter."""
    key = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    if not key or not key[0].isalpha():
        key = f"activity_{key}".rstrip("_")
    return key[:TYPE_KEY_MAX_LENGTH].rstrip("_")


def _sample_manifest_fields(type_key: str) -> dict[str, Any]:
    # Enough of a manifest to let validate_manifest judge the type key alone.
    return {
        "contract_version": "1",
        "type_key": type_key,
        "version": "0.1.0",
        "label_vi": "x",
        "label_en": "x",
        "config_schema": {},
        "payload_schema": {},
        "supports_progress": True,
        "supports_score": False,
        "service_base_url": "https://activity.example.com",
    }


# --- check, config-schema, serve --------------------------------------------------------------


def _check(args: argparse.Namespace) -> int:
    activity, manifest = _load_project(args)
    print(
        f"OK: {args.manifest} ({manifest['type_key']} {manifest['version']}) "
        f"matches {type(activity).__module__}:{type(activity).__qualname__}"
    )
    return 0


def _config_schema(args: argparse.Namespace) -> int:
    activity = _load_activity(args.app)
    print(json.dumps(activity.describe_config(), indent=2, ensure_ascii=False))
    return 0


def _serve(args: argparse.Namespace) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    activity, manifest = _load_project(args)
    try:
        lms = LmsClient.from_env()
    except ValueError as exc:
        raise CliError(f"LMS client: {exc}") from None
    port = args.port if args.port is not None else _env_int(ENV_PORT, DEFAULT_PORT)
    session_ttl = _env_int(ENV_SESSION_TTL, DEFAULT_SESSION_TTL_SECONDS)
    origins = args.cors_origin or os.environ.get(ENV_CORS_ORIGINS, "").replace(",", " ").split()
    service = ActivityService(
        activity, lms, manifest, cors_origins=origins, session_ttl=session_ttl
    )
    try:
        server = make_server(service, args.host, port)
    except OSError as exc:
        raise CliError(f"cannot listen on {args.host}:{port}: {exc.strerror}") from None
    host, bound_port = server.server_address[:2]
    if not origins:
        logger.warning(
            "no CORS origin set (%s): browsers will refuse calls from the frontend bundle",
            ENV_CORS_ORIGINS,
        )
    # Flushed at once so a supervisor (or a test) waiting for this line sees it.
    print(
        f"evo-activity: serving {manifest['type_key']} {manifest['version']} "
        f"on http://{host}:{bound_port}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def _load_project(args: argparse.Namespace) -> tuple[AbstractActivity, dict[str, Any]]:
    activity = _load_activity(args.app)
    try:
        manifest = load_manifest(args.manifest)
        check_activity_matches(manifest, activity)
    except ManifestError as exc:
        lines = "\n".join(f"  - {p}" for p in exc.problems)
        raise CliError(f"{args.manifest} is not a valid manifest ({exc.code}):\n{lines}") from None
    return activity, manifest


def _load_activity(spec: str) -> AbstractActivity:
    module_name, _, class_name = spec.partition(":")
    # The project directory is where the user runs the command.
    cwd = os.getcwd()
    if cwd not in sys.path:
        sys.path.insert(0, cwd)
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        if exc.name == module_name:
            raise CliError(
                f"no module {module_name!r} here; run from the project directory or pass --app"
            ) from None
        raise
    if class_name:
        cls = getattr(module, class_name, None)
        if not (inspect.isclass(cls) and issubclass(cls, AbstractActivity)):
            raise CliError(f"{spec} is not an AbstractActivity subclass")
    else:
        found = [
            c
            for c in vars(module).values()
            if inspect.isclass(c)
            and issubclass(c, AbstractActivity)
            and c is not AbstractActivity
            and c.__module__ == module.__name__
        ]
        if len(found) != 1:
            names = ", ".join(c.__qualname__ for c in found) or "none"
            raise CliError(
                f"{module_name} must define exactly one AbstractActivity subclass (found {names}); "
                "pass --app MODULE:CLASS"
            )
        cls = found[0]
    try:
        return cls()
    except MissingHookError as exc:
        raise CliError(str(exc)) from None
    except ActivitySdkError as exc:
        raise CliError(f"{cls.__qualname__}: {exc}") from None


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        raise CliError(f"environment variable {name} must be an integer") from None


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
