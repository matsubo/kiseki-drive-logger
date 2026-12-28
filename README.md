# KISEKI Drive Logger

[日本語](README.ja.md) · [Website](https://kiseki-linux.teraren.com/en/) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [License](LICENSE)

KISEKI Drive Logger turns a handheld game console, the Anbernic RG40XX H with ROCKNIX, into extra gauges, a drive logger and a lap timer for your car. Position and G come from a RaceBox Micro, the car's readings from an OBDLink MX+. It works without an account and without a network. The app is in Japanese.

Lap timing is for closed courses only. On public roads the app shows where you are on the map, and no times. It is rough and built by one person, and it has been tried on one handheld and in one car.

It is free software under the [GPL-3.0-or-later](LICENSE). [What that means](#license), in plain words.

## Install

Follow <https://kiseki-linux.teraren.com/en/install/>. After that the app updates itself from its own screen.

## Help and bugs

Look at the [help page](https://kiseki-linux.teraren.com/en/help/) first. If it has no answer, write in the [issues](../../issues), in English or Japanese: the version of the app (設定 → 情報), your handheld and the version of its OS, what you did, what happened, and what you expected.

Anybody can read the issues. Leave out positions, recordings of real drives, number plates, vehicle or device numbers, and keys. Report a security problem privately, as [SECURITY.md](SECURITY.md) says.

## Run the tests

You need Linux or macOS and [uv](https://docs.astral.sh/uv/), but no handheld and no car. The tests use made-up data and reach no network.

```sh
uv run --no-project --python 3.14 --with pygame-ce==2.5.8 python -B tests/quick.py
```

`--slow` runs the long ones instead. They need the font Noto Sans CJK: installed, or as `site/shots.py` fetches it.

## Find your way in the code

[How it works](https://kiseki-linux.teraren.com/en/design/) follows a reading from the sensor to the screen and the files, and says what to touch when you add something. How to send a change is in [CONTRIBUTING.md](CONTRIBUTING.md).

| Folder | What is in it |
|---|---|
| `rocknix/` | The app, its data and its tests. The master of the speed cameras and public roads is [KISEKI Web](https://kiseki.teraren.com/api/v1/data): the files here are copies, made by `deploy/rocknix/take_master.py` |
| `src/glt/`, `tests/` | Parts that the app shares with older tools for a computer, those tools, and their tests |
| `deploy/rocknix/` | Start script, the ZIP, the recipe of the Python that comes with the app, and [how a version goes out](docs/release.md) |
| `site/`, `deploy/site/` | The website, and what brings it to its server |
| `docs/` | Guides, in Japanese: [the app](docs/rocknix.md); [circuits](docs/research/jp-circuits.md), [roads](docs/research/jp-passes.md) and [speed cameras](docs/research/jp-cameras.md) and their sources; the tools for a computer: [recorder](docs/core.md), [screen](docs/native.md), [live view](docs/live.md), [receivers](docs/receivers.md), [import](docs/intake.md), [backup](docs/backup.md), [bundle](docs/bundle.md) |

## License

Copyright (C) 2026 [@suisupokun](https://x.com/suisupokun). The licence is the [GPL-3.0-or-later](LICENSE), with additional terms about the name in [NOTICE](NOTICE). This is what they say in plain words; what counts is their own text.

**You may**, free of charge and without asking:

- use the app
- change it
- pass it on or sell it, changed or not

**If you pass it on**, you must:

- give the source code too, under the same licence
- keep the copyright and licence notices

**If you changed it** before you pass it on, you must also:

- say that you changed it, in its documentation and where it shows its name and version
- give it a name other than KISEKI or @suisupokun; you may say that it is based on KISEKI Drive Logger

What you change for yourself alone you need not show to anybody.

**There is no warranty.** You use the app at your own risk, as far as the law allows.

**Parts by others** have licences of their own: the map data, the OBD formulas, the fonts and the icons. [NOTICE](NOTICE) lists them. Our own lists of speed cameras, `rocknix/cameras-own.json` and `rocknix/cameras-removed.json`, are under CC BY 4.0; the speed cameras in the app are [not all there are](docs/research/jp-cameras.md).
