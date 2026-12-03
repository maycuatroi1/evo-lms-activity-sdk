# Example: multiple-choice quiz

A complete activity: the instructor writes the questions in the activity's configuration, the
learner answers them in the bundle, and the service marks the answers and writes progress and the
score to the LMS. The answer key stays in the service; the bundle only gets the questions.

| File | What it is |
|---|---|
| `activity.py` | The `AbstractActivity` subclass: config form, launch, submit, grade. |
| `manifest.json` | The package manifest (contract v1). |
| `frontend/` | The bundle's page, script and style, on `@evo-lms/activity-sdk`. |
| `build.mjs` | Puts the bundle together in `dist/` (and a zip with `--zip`). Node 20+, no dependencies. |
| `Dockerfile`, `.env.example`, `requirements.txt` | Running the service. |

The [quickstart](../../docs/quickstart.md) explains each step. To run this example from a clone
of the repository:

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e ../../python
evo-activity check

# Terminal 1: the bundle and the dev LMS
node build.mjs --service-url http://127.0.0.1:8000 --parent-origin http://127.0.0.1:9000
python ../dev-lms/dev_lms.py --bundle dist

# Terminal 2: the service
EVO_LMS_BASE_URL=http://127.0.0.1:9000 EVO_LMS_CLIENT_ID=dev-client EVO_LMS_CLIENT_SECRET=dev-secret \
EVO_ACTIVITY_CORS_ORIGINS=http://127.0.0.1:9001 evo-activity serve
```

Then open http://127.0.0.1:9000/. Without `--config`, the dev LMS gives the activity an empty
configuration and the service uses its three sample questions; `--config questions.json` with
`{"questions": [{"prompt": "...", "choices": ["a", "b"], "answer": 1}]}` uses yours.

CI runs `evo-activity check` on this example, the service against the dev LMS
(`python/tests/test_examples.py`) and `build.mjs` (`js/test/example.test.js`).
