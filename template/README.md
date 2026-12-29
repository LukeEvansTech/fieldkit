# Starting a new collector app

A working skeleton: it reads its sources, stores listings, mails the new ones with
photos, and serves a page, `/health`, `/metrics` and the phone's `/api/v1`. Copy it, rename
it, then replace the sources, the schema and the pages with the app's own. `APP.md` in fieldkit
is the specification the finished app must meet.

## Steps

1. **Repository.** Create it the estate's way (a pull request to the repository that manages
   GitHub repositories), public or private as its data requires. What you own and what you paid
   belongs in the app's database or a private repository.
2. **Copy** this directory into the new repository and rename `myapp`, `Myapp` and `MYAPP`
   throughout (directory, imports, environment prefix, Dockerfile labels, manifests).
   Add the app's identity row to fieldkit's `identities.json` first: the rename turns `IDENTITY`
   in `myapp/web.py` into its key, and the app does not start without the row.
3. **CI.** Keep `.github/workflows/docker-publish.yml`. Copy `lint.yml`, `security-scans.yml`,
   `.github/linters/`, `.github/merge-rows`, `.renovaterc.json5` and `.lefthook.toml` from
   fieldkit itself; add `build-and-push` to `merge-rows` and `dockerfile` to the checkov
   frameworks.
4. **Pin.** Set the fieldkit tag in `requirements.in`, then compile `requirements.txt`
   (`uv pip compile requirements.in -o requirements.txt`).
5. **Sources.** Replace `sources.py`. Look for a feed first (`collect.woo`; a Shopify shop refuses a
   plain read of `products.json`, so the app fetches it and hands it to `collect.shopify_items`);
   render a page only when there is none, and give it `href_match` or `img_match`.
6. **Judging.** Rules go in their own pure, tested module, `judge.py`. A model call goes
   through `fieldkit.llm_cache.ask` so a re-run does not pay twice. The skeleton judges against
   a taste profile (below); rewrite the prompt for what the app collects and keep its note rule.
7. **Tests.** `tests/test_app.py` holds the behaviours every collector must keep: baseline,
   new listings mailed once, a failed send retried, a failed source not counted.
8. **Cluster.** `deploy/README.md` is the worked example for the home cluster: every manifest
   the app needs, to create under `kubernetes/apps/custom/<app>/`. The shared
   alerts there follow the schedule: a daily sweep alerts after 36 hours.
9. **Releases.** After the first deploy, `deploy/release.sh <version> --yes` tags, waits for
   the image and opens the cluster pull request that pins it.

## Personal data

The repository is public, so it never carries what you own, what you paid or anything else
about you: no data file, no fixture, no seed in the schema. That data goes in through the
`/import` route (the Load data form on the Runs page: a `kind` and a JSON file) or, from a
shell beside the database, `python -m myapp load owned FILE` (or `load profile FILE`). Both
replace what is stored in one transaction and refuse a file they cannot read whole. The
skeleton's first kind is `owned`,
a list of `{"name": "...", "paid": "..."}`; replace it with the app's own in `imports.py`, and
keep the files themselves out of the repository.

## The taste profile

The other kind is `profile`: four lists of text, as in `profile.example.json`.

| Part      | What it holds                        | Who applies it                              |
| --------- | ------------------------------------ | ------------------------------------------- |
| `likes`   | What you collect                     | The model                                   |
| `never`   | What you never want                  | The keyword pass, and the model             |
| `exclude` | Words that hide a listing            | The keyword pass                            |
| `notes`   | Anything else, a line each, in prose | The model, from the photo as well as a name |

The keyword pass is code (`judge.hidden`): a whole-word match in a listing's name, tags or
the path of its address, before any model call and again on what a mail is about to carry. The model then
drops a listing a note rules out, so a line such as "no novelty shapes" changes the next mail
with no code change. Without `MYAPP_LLM_URL`, or with nothing in `likes`, `never` and `notes`,
the keyword pass decides alone and no model is asked. A listing the
model gave no verdict on is not mailed; it stays new and is asked about at the next sweep, and
the Runs page shows how many were held. A sweep in which the model answered nothing is a
failed run, and says so once.

## Run it

```sh
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
python -m myapp sweep --no-notify
python -m myapp serve
python -m myapp push-phones            # the phones registered for alerts; sends nothing
python -m myapp push-forget a1b2c3d4   # remove one, by the characters push-phones shows
python -m myapp push-test              # one test alert to every registered phone
```

`serve` answers this machine only. Set `MYAPP_BIND=0.0.0.0` to open it from another one, as the
image does.
