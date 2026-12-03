# Dev LMS

`dev_lms.py` stands in for EVO LMS on your machine, so you can run an activity end to end before
EVO has registered anything. Python 3.10 or later, standard library only.

```sh
python dev_lms.py --bundle path/to/dist [--port 9000] [--config config.json]
```

- `http://127.0.0.1:9000/api/activity-sdk/v1`: the SDK endpoints of contract v1 your service
  calls (`POST /token`, launch verify, context, progress, score), with the development credential
  `EVO_LMS_CLIENT_ID=dev-client` and `EVO_LMS_CLIENT_SECRET=dev-secret`. It opens nothing but this
  process.
- `http://127.0.0.1:9000/`: a class page that loads the bundle in a sandboxed iframe, mints a
  single-use launch ticket and hands it over with `evo:init`. It lists the messages the bundle
  posts and the progress and scores your service wrote. **Mở lại (vé mới)** starts a new launch,
  **Đổi sáng/tối** sends `evo:theme`; tick **Chỉ xem (giảng viên)** before **Mở lại (vé mới)** to
  launch read only.
- `http://127.0.0.1:9001/`: the bundle directory, on a second origin as in the LMS.

`--config` is a JSON file with the activity's configuration, as an instructor would have saved
it; without it the configuration is `{}`.

It checks the shape of each request, refuses unknown fields, scores above `max_score` and a
resent `submission_id` with another body, as the LMS does. It does not check permissions, access
rules or the manifest (use `evo-activity check`), keeps everything in memory, and draws new ids
at each start. It is a development tool, not part of the contract: the real LMS is the reference.
