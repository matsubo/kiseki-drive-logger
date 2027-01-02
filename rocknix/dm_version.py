# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The app's version and the history of its changes: the one source for the screens, the update and the site."""
import os
from pathlib import Path
import re


# Bump per released batch of changes (semantic versioning), with a new first entry in CHANGES.
VERSION = '0.9.10'
# Newest first: version, day, and up to five lines in Japanese and in English. The first three go into the description
# that the handheld shows before an update.
CHANGES = (
    ('0.9.10', '2027-01-02',
     ('オービスを 139 か所追加し、全国 376 か所に。一般道も増加',
      '今もあるか未確認の所も入れました。通知はほかと同じです',
      '0.9.9 は、更新するまで 237 か所のままです',
      '未確認の所は KISEKI Web の一覧で分かります',
      '全部ではありません。通知がなくても、ないとは限りません'),
     ('139 more speed cameras, many on ordinary roads: 376 places in Japan',
      'Some are places that nobody has confirmed of late. They warn like the others',
      '0.9.9 keeps its 237 places until it is updated',
      'The list at KISEKI Web says which places are not confirmed',
      'Still not all of them. No warning does not mean no camera')),
    ('0.9.9', '2026-12-28',
     ('受け取ったデータを、使う前にもっと厳しく確かめます',
      'オービスを 2 か所追加し、全国 237 か所に'),
     ('Checks the data it receives more strictly before using it',
      'Two more speed cameras: 237 places in Japan')),
    ('0.9.8', '2026-12-28',
     ('オービスと公道のデータが、更新を待たずに新しくなります',
      '1 日 1 回、停車中に KISEKI Web から。使うのは次の起動から',
      'データの日付は、設定 → 情報 → アプリの更新 に出ます',
      '制限速度も出るオービスを、66 か所から 89 か所に'),
     ('New data on speed cameras and public roads arrives without an update of the app',
      'Once a day while parked, from KISEKI Web, and used from the next start. The handheld sends nothing about you or itself',
      'The screen for updates shows the date of the data',
      'The speed limit is known at 89 speed cameras, up from 66')),
    ('0.9.7', '2026-12-28',
     ('オービスを 25 か所追加（北海道、石川、香川、沖縄など）',
      'もうないとみられる 19 か所は、通知しないように',
      '合わせて全国 235 か所。通知がなくても、ないとは限りません'),
     ('25 more speed cameras, in Hokkaido, Ishikawa, Kagawa, Okinawa and elsewhere',
      'No warning any more at 19 places where the camera seems to be gone',
      '235 places in Japan in all. No warning does not mean no camera')),
    ('0.9.6', '2026-12-28',
     ('温度の警告に音（設定で切れます）。サーキットにもシフト灯',
      '手動送信は自動送信と同じ内容から（位置も）。オフなら前回',
      'サーキットは 1 分後に自動送信も。今オンなら選ぶまで 10 分',
      'ベストは次のヒートへ。周のタイムを大きく。区間最速と理論',
      '履歴と終了時に距離と時間。統計は操作が隠れず、速度はなし'),
     ('The temperature warning sounds too (you can switch the sound off), and the circuit screens have a shift light',
      'Sending by hand starts with the contents of your automatic sending, with the position if that includes it; if that is off, with what you last sent by hand',
      'Circuit runs can be sent automatically after 1 minute. If automatic sending is on already, it stays at 10 minutes until you choose the 1 minute',
      'The best lap of the day goes on into the next heat, the lap just done is shown large, and a run shows its fastest sectors and theoretical best',
      'The list of drives and the end of a recording tell distance and time; the statistics no longer cover the button hints when parked, and leave out speed')),
    ('0.9.5', '2026-12-28',
     ('オービスを 32 か所追加し、全国 229 か所に。高速道路が中心',
      '全部ではありません。通知がなくても、ないとは限りません',
      'オービスの一覧を読めない時も起動し、そのことを知らせます'),
     ('32 more speed cameras, mostly on motorways: 229 places in Japan',
      'Not all of them: no warning does not mean no camera',
      'Starts even if a list of cameras cannot be read, and says so')),
    ('0.9.4', '2026-12-27',
     ('ライセンスに名前の条件を追加。改造版は別の名前で',
      'アプリの動きは 0.9.3 と同じです'),
     ('The licence now has terms about the name: a modified version needs another',
      'The app itself works as in 0.9.3')),
    ('0.9.3', '2026-12-26',
     ('ライセンスが GPL-3.0-or-later に。配ることも、変えることもできます',
      '作者の名前は @suisupokun に',
      'アプリの動きは 0.9.2 と同じです'),
     ('Now under the GPL-3.0-or-later: you may pass it on and change it',
      'The author is named @suisupokun',
      'The app itself works as in 0.9.2')),
    ('0.9.2', '2026-12-26',
     ('公道の神宮外苑は「峠」の地図へ。ラップは計りません',
      '神宮外苑の前のラップは表示しません（記録は残ります）',
      '停車中の速度が 1 km/h のまま残らないように'),
     ('Jingu Gaien, a public road, is now a map under 峠, without lap times',
      'Its earlier lap times are no longer shown; the recordings stay',
      'The speed no longer stays at 1 km/h in a parked car')),
    ('0.9.1', '2026-12-26',
     ('グラフを 6 分割に', '電池の左のカードのマークを小さく'),
     ('Six graphs at once', 'A smaller card mark beside the battery')),
    ('0.9.0', '2026-12-26',
     ('アプリを本体から更新。起動しない版なら、前の版に戻る',
      'KISEKI Web の自分のコースを、ラップタイマーで使える',
      'Python も一緒に配るので、OS の更新の影響を受けにくい',
      '初めての時も、ZIP を 1 つ置くだけで入れられる'),
     ('Updates itself from the handheld, and goes back if the new version does not start',
      'Your own courses of KISEKI Web in the lap timer',
      'Brings its own Python, so that an update of the system disturbs it less',
      'The first installation takes a single ZIP too')),
    ('0.8.6', '2026-12-25',
     ('L2+R2 は 1 秒で一時停止と再開、3 秒で終了',
      '記録ファイルが Web の規約の同意待ちなら、そう表示',
      '電池の左にカードのマーク：OK・NG と読み書きを表示',
      '車が OBD で出す値すべてと、記録ファイルも Web に保存',
      '本体をなくしたら、Web から連携と走行記録を消せる'),
     ('L2+R2: 1 second pauses and resumes, 3 seconds ends the recording',
      'Says so when the recorded files wait for the new terms of KISEKI Web',
      'A card mark beside the battery: OK or NG, reading and writing',
      'Saves everything the car gives over OBD, and the recorded files, on KISEKI Web',
      'If the handheld is lost, KISEKI Web can unlink it and erase its runs')),
)
NOTES = CHANGES[0][2]


def serial(version):
    """The number of a version's description on the site: the handheld takes no lower one. Up to 99 follow it for taking
    the version back, before the next version's."""
    major, minor, patch = map(int, version.split('.'))
    return ((major * 1000 + minor) * 1000 + patch) * 100


SERIAL = serial(VERSION)


# The release's folder on the card (dm_release), or 'dev' from a checkout.
_DIR = Path(__file__).resolve().parent.parent.name
DIGEST = _DIR if re.fullmatch('[0-9a-f]{64}', _DIR) else None
RELEASE = DIGEST[:12] if DIGEST else 'dev'
# The starter runs this release for the first time (dm_release).
ON_TRIAL = bool(DIGEST and os.environ.get('KISEKI_TRIAL'))
