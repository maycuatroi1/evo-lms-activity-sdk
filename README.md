# EVO LMS Activity SDK

SDK for building learning activities that run inside EVO LMS. A school's developers write an
activity in two parts:

- a frontend bundle that the LMS loads in a sandboxed iframe, built on the JS library;
- a backend service that the school runs itself, built on the Python base, which reports progress
  and scores back to the LMS.

The LMS keeps grades and progress. The wire format between the three parts is the contract in
[`contracts/activity-sdk.contract.json`](contracts/activity-sdk.contract.json), version 1.0.

**Start here:** [docs/quickstart.md](docs/quickstart.md) goes from an empty directory to an
activity running in a class page of the local [dev LMS](examples/dev-lms): install, write the
activity class, declare the manifest, serve it, package the frontend, then register it with EVO.

| Where | What |
| --- | --- |
| [`docs/quickstart.md`](docs/quickstart.md) | The quickstart. |
| [`docs/error-codes.md`](docs/error-codes.md) | Every error code, when it comes and what to do. |
| [`examples/quiz`](examples/quiz) | A complete activity: service, manifest, frontend, build script. |
| [`examples/dev-lms`](examples/dev-lms) | A local stand-in for EVO LMS, to try an activity end to end. |

| Package | Path | Name |
| --- | --- | --- |
| Python backend base | [`python/`](python/) | `evo-lms-activity-sdk` |
| JS frontend library | [`js/`](js/) | `@evo-lms/activity-sdk` |

**Status:** early. The Python package has `AbstractActivity`, the LMS client `LmsClient` and the
`evo-activity` command (`init` a sample project, `serve` it); the JS library has the frame
handshake, launch, save and submit through the school's service, resize and theme
([`js/PROTOCOL.md`](js/PROTOCOL.md)). Neither is on PyPI or npm yet: install them from a clone.
Registering a package and adding it to a class on EVO's side are still being built; the quickstart
says what exists today.

## Develop

```sh
# Python
cd python
python -m venv .venv && . .venv/bin/activate
pip install -e '.[test]'
pytest

# JS (Node 20 or later)
cd js
yarn test
```

## License

Apache License 2.0, see [LICENSE](LICENSE).
