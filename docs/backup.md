# 合成走行 1 件のローカルバックアップと復元

`glt.backup` は開発 PC 上で、確定した合成走行を自分で選び、別のディレクトリへコピーして照合する道具。**平文**なので、信頼できる自分のローカル領域と合成データにだけ使う。実車・ベンチ収録・実カード・自宅サーバーには使わない。自動転送、ネットワーク接続、暗号化、実媒体の検出・切替は行わない。復元手順のうち、ローカルで確認できる部分に限る。

## 空の作業領域で試す

リポジトリ直下、Python 3.11 以降で実行する。ライブラリ・バックアップ先・復元先は別々の既存ディレクトリを使う。自分が所有する実体パスで、ディレクトリは `0700`、対象ファイルは `0600`。親子関係のある保存先、リンク、保護・ごみ箱・転送中の内部フォルダーを指定しない。

```sh
export PYTHONPATH=src
work=$(mktemp -d)
work=$(cd "$work" && pwd -P)
mkdir -m 700 "$work/library" "$work/backups" "$work/restored"
file=$(python3 -m glt.analysis --demo --record-dir "$work/library" --output "$work/report.html")
id=$(basename "$file" .sqlite3)
python3 -m glt.library --root "$work/library" inspect "$id"
```

1. ID・保護状態・件数を確認する。記録・閲覧を閉じる。直前の `inspect` または `list` にある対象行の `token` を次の `TOKEN` に入れる。バックアップ先は `--backup`、元のライブラリは `--root`。

   ```sh
   python3 -m glt.backup --backup "$work/backups" --root "$work/library" save "$id" --confirm TOKEN
   ```

2. `saved` または `unchanged` を確認してから、保存したデータだけを読み直す。`verify` には元のライブラリは不要。`verified`、ID、状態、サイズ、`sha256` を確認する。

   ```sh
   python3 -m glt.backup --backup "$work/backups" verify "$id"
   ```

3. 今度は `verify` の `token` を `VERIFY_TOKEN` に入れ、**復元先**を `--root` で指定する。`restored` または `unchanged` の後、`inspect` で保護状態・件数・周回結果を比較する。

   ```sh
   python3 -m glt.backup --backup "$work/backups" --root "$work/restored" restore "$id" --confirm VERIFY_TOKEN
   python3 -m glt.library --root "$work/restored" inspect "$id"
   ```

## 何が復元されるか

- 1 件の `<ID>.glt-backup/` に、SQLite 第 2 版の `<ID>.sqlite3` と `manifest.json` だけを保存する。目録には形式の版、ID、保護状態、バイト数、DB と目録の SHA-256 が入る。復元前に目録と実ファイルを照合し、DB の形式・ID・記録状態・測定値も読み直す。ハッシュは破損検出用で、署名や本人認証ではない。確認トークンも権限を付与しない。
- 確定済みの `active` と `protected` だけが対象。保護中なら復元先でも保護される。走行時点の設定スナップショットは DB 内の履歴として残るが、本体設定には適用しない。設定ファイル・秘密情報・同意・権限・送信待ちジョブ・ごみ箱・外部出力はコピーしない。索引とベストは復元した走行から `glt.library` が読み直す。
- 同じ ID・同じ DB 内容・同じ保護状態なら `unchanged` で書き換えない。異なる内容・保護状態、同名のごみ箱項目、未処理の WAL・共有メモリ・ジャーナルがあれば停止する。元の走行も既存バックアップも上書きしない。競合時は別の空の保存先を明示する。
- 宛先内の `.glt-partial-` で始まる一時領域でコピーを同期・再読・照合し、上書きしない移動で確定する。中断で残った一時領域は完成品として扱わない。成功応答を受け取れなかったら、バックアップは `verify`、復元先は `inspect` で確認し、選択をやり直して再実行する。失敗時に別の場所へ自動で保存しない。
- `stale` / `changed` は選択のやり直し、`busy` は記録・参照の終了、`mismatch` はパス・所有者・権限の確認が必要。`corrupt` は原本を残して中止する。同期・排他移動が利用できない環境では成功を報告しない。
