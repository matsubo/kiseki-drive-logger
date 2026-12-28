# KISEKI Drive Logger

[English](README.md) · [サイト](https://kiseki-linux.teraren.com/) · [開発への参加](CONTRIBUTING.md) · [セキュリティ](SECURITY.md) · [ライセンス](LICENSE)

携帯ゲーム機 Anbernic RG40XX H（ROCKNIX）を、車の追加メーター、走行の記録、ラップタイマーにするアプリです。位置と G は RaceBox Micro から、車の値は OBDLink MX+ から受け取ります。アカウントもネットワークも要りません。

ラップの計測は、クローズドコースのためのものです。公道では、地図の上の今いる所だけを出し、タイムは出しません。一人で作っている荒削りなアプリで、試した本体は 1 機種、車は 1 台です。

[GPL-3.0-or-later](LICENSE) の自由なソフトウェアです。何ができるかは、[ライセンス](#ライセンス)にやさしい言葉で書きました。

## 入れ方

<https://kiseki-linux.teraren.com/install/> の手順のとおりです。その後は、アプリの画面から更新できます。

## 困った時と、不具合

まず、サイトの[困った時](https://kiseki-linux.teraren.com/help/)を見てください。答えがなければ、[Issues](../../issues) に、アプリの版（設定 → 情報）、本体と OS の版、何をしたか、何が起きたか、どうなるはずだったかを書いてください。日本語で書けます。

Issues は、だれでも読めます。位置、実際の走行の記録、車のナンバー、車や機器の番号、鍵は書かないでください。安全に関わる問題は、[SECURITY.md](SECURITY.md)（英語）のとおり、非公開で知らせてください。

## テストを動かす

Linux か macOS と [uv](https://docs.astral.sh/uv/) が要ります。本体も車も要りません。テストは作ったデータを使い、ネットワークにつなぎません。

```sh
uv run --no-project --python 3.14 --with pygame-ce==2.5.8 python -B tests/quick.py
```

`--slow` を付けると、代わりに長いテストを動かします。フォント Noto Sans CJK が要ります（入っているか、`site/shots.py` を 1 回動かして受け取ったもの）。

## コードの歩き方

[しくみ](https://kiseki-linux.teraren.com/design/)に、値がセンサーから画面とファイルに届くまでと、何かを足す時に触る所を書いています。変更の送り方は [CONTRIBUTING.md](CONTRIBUTING.md)（英語）にあります。

| フォルダー | 中身 |
|---|---|
| `rocknix/` | アプリ、そのデータとテスト。オービスと公道のデータの元は [KISEKI Web](https://kiseki.teraren.com/api/v1/data) にあり、ここにあるのは `deploy/rocknix/take_master.py` で作ったコピーです |
| `src/glt/`、`tests/` | アプリが PC 用の古い道具と一緒に使う部分、その道具とテスト |
| `deploy/rocknix/` | 起動スクリプト、ZIP、アプリと一緒に配る Python の作り方、[版の出し方](docs/release.md)（英語） |
| `site/`、`deploy/site/` | サイトと、サイトをサーバーに届ける仕組み |
| `docs/` | 手引き：[アプリ](docs/rocknix.md)。データの出どころ：[サーキット](docs/research/jp-circuits.md)、[峠と公道](docs/research/jp-passes.md)、[オービス](docs/research/jp-cameras.md)。PC 用の道具：[記録](docs/core.md)、[画面](docs/native.md)、[ライブ計器](docs/live.md)、[受信試験](docs/receivers.md)、[取り込み](docs/intake.md)、[バックアップ](docs/backup.md)、[配備の準備](docs/bundle.md) |

## ライセンス

Copyright (C) 2026 [@suisupokun](https://x.com/suisupokun)。ライセンスは [GPL-3.0-or-later](LICENSE) で、名前についての追加の条件が [NOTICE](NOTICE) にあります。ここに書くのは、そのやさしい説明です。正しいのは、もとの文です。

**できること**（無料で、許可も要りません）

- アプリを使う
- 変える
- そのままでも、変えたものでも、人に渡す、売る

**人に渡す時に、すること**

- ソースコードも、同じライセンスで渡す
- 著作権とライセンスの表示を残す

**変えたものを渡す時に、さらにすること**

- 変えたことを、説明の文書と、名前と版が出る所に書く
- KISEKI や @suisupokun とは別の名前にする（「KISEKI Drive Logger をもとにした」と書くのはかまいません）

自分で使うために変えただけなら、だれかに見せる必要はありません。

**保証はありません。** 法律で認められる範囲で、自分の責任で使ってください。

**ほかの人が作った部分**には、それぞれのライセンスがあります。地図のデータ、OBD の計算式、フォント、アイコンです。[NOTICE](NOTICE) に一覧があります。自作のオービスの一覧 `rocknix/cameras-own.json` と `rocknix/cameras-removed.json` は CC BY 4.0 です。アプリに登録したオービスは[全部ではありません](docs/research/jp-cameras.md)。
