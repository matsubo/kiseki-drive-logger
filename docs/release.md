# Releases of the app and of the site

**Raise `VERSION` in `rocknix/dm_version.py`, put what changed at the top of `CHANGES`, and merge to `main`.** If the tests pass, the version goes out by itself. Handhelds then say that there is a new version; it is installed only when the driver asks for it. A change of the pages under `site/` goes out with every merge.

## How it goes

1. [`release.yml`](../.github/workflows/release.yml) runs the tests on GitHub's own machines: the quick ones, the ZIP twice with the same result, the first start on an ARM machine, the site.
2. If `VERSION` is higher than the one that is offered, it signs the description of the version and makes the GitHub release `vX.Y.Z`: the ZIP, the runtime, the source of its LGPL parts, and the signed description ([`release.py`](../deploy/rocknix/release.py)).
3. It builds the pages, packs them, and signs their number and SHA-256. The number is the time of signing.
4. The GitHub release `live` is not a version. It holds two small files that name what the site is to show: `app.json` and `pages.json`, each a signed text with its signature.
5. Beside the web server runs [`pull.py`](../deploy/site/pull.py). Every two minutes it looks into `live`, and takes only what one of the two public keys has signed and what has a higher number than before. Files go first and are looked at from outside; then the description. New pages are unpacked into a folder of their own, and a link switches to them. If they do not show from outside, it switches back. If that goes on for a day, or `live` is gone, an alarm of the cluster says so.
6. The last job waits until the site shows all of it. If it is red, the site did not fetch: what was out before is still out.

If GitHub is away, the site goes on with what it has. The server holds no login and no key, and runs nothing that it fetches.

## The data that goes with a version

The speed cameras and the public roads have their master at KISEKI Web. Handhelds fetch it by themselves, once a day; a version brings a copy for the first start. Renew it before you raise `VERSION`:

```bash
python -B deploy/rocknix/take_master.py
```

It writes `rocknix/cameras*.json`, `rocknix/passes.json` and `rocknix/data.json`, and says how many places warn. Never edit these files by hand. Handhelds compare place by place. They refuse data by which more than 5 % of the places in use, or more than 15 % of those of their version, would no longer warn the same way, and data with more than 5 % more places. To change that much, use `--fewer` and release a version. The circuits (`rocknix/courses.json`) are still kept here.

A version with many more or fewer places goes out before the Web has them. The Web writes what it will answer into a folder (`manage.py cameras answers FOLDER`, in its repository), and `take_master.py --fewer --from FOLDER` takes it from there. The new version refuses the old lists of the Web in the meantime; 0.9.9 refuses many more places at once, and keeps those that it has until it is updated.

## What you may want to do

| | |
|---|---|
| Offer an old version again | `gh workflow run release.yml --ref main -f back=0.9.4` (works while versions are held back) |
| Hold versions back | `gh variable set RELEASES --body off` |
| Go on, and release what is on `main` | `gh variable delete RELEASES && gh workflow run release.yml --ref main` |
| Take pages back | Revert the commit. It goes out under a new number |
| See how it went | `gh run list --workflow release.yml` |

- A version that was taken back cannot come again. Mend it and raise the number.
- Only the run of the newest commit of `main` offers pages. An old run that is started again does not bring its pages back.
- The oldest version to go back to is the oldest one with a release in this repository.
- `v1/files/` on the site only grows. Every file there is named by its SHA-256 and never changes.
- Raising pygame-ce in the runtime changes `deploy/rocknix/sources.json` too.
- The first ZIP that somebody installs by hand is not protected by the signature, only by the SHA-256 on the page.

## The keys

`UPDATE_KEY` is a secret of the environment `release`, which only `main` may use. The jobs that hold it run this repository's own Python and actions by GitHub, nothing else. Its public half is `rocknix/update-2.pem`, in use since 0.9.5; `update-1.pem`, which signed the versions before, belongs to the reserve key, which is not at GitHub. The app takes either.

Whoever can write to `main` can put out a version and pages, and can change the workflow so that it shows the key. That is why outside changes are read before they are merged. They reach no further than the site's pages and the app.

## The description

`v1/stable.json`, and the Ed25519 signature over exactly its bytes, `v1/stable.json.sig` (64 bytes). `publish.py` makes it, `rocknix/dm_update.py` reads it.

| Field | Meaning |
|---|---|
| `format` | `1`. Raised only if old apps cannot read it. The text for the pages has `"pages"` here, so that neither is taken for the other |
| `serial` | The number. A handheld takes no lower one than it has seen. `0.9.1` is `900100`; an old version offered again gets the next number |
| `version`, `date`, `notes` | For the screen. The notes come from `CHANGES` |
| `min_version` | The oldest version that can take this one directly |
| `targets[]` | One for each kind of handheld: `os`, `os_from`, `device`, `cpu`, and `parts` |
| `targets[].parts` | `app` and `runtime`, each with `url`, `sha256` and `size`; `name` of the app is the SHA-256 of its list of files |

An archive is at most 40 MiB, unpacked at most 50 MiB.

## Try it on your own handheld first

[`trial.py`](../deploy/rocknix/trial.py) makes versions of the present commit that are signed with throwaway keys and ask a site on your own computer: a good one, one that does not start, and one with a foreign signature.
