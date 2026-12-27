# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""640×480 Web sheets. Pairing codes and account data bypass the texture cache."""
from datetime import datetime
from math import ceil
from time import monotonic

import pygame as pg

from dm_core import T
from dm_display import LEFT_OF_CARD
from dm_pids import VALUES
from dm_web import LOCAL, MIGRATE, PAGE
from dm_web_api import BUSY, CONFLICT, CROWDED, GHOST_REQUIRED, HOST, LEGACY_REQUIRED, LINK_URI, URI, VISIBILITY_CHANGED
from dm_sessions import ADDITIONS, BLOCKED, held
from dm_web_auto import CIRCUIT_GRACE, CONTENT, FORMATS, GRACE, LABELS, MAPLESS, MAPLESS_NOTE
from dm_web_files import FULL as FILES_FULL, KEEP_DAYS
from dm_web_v2 import SCHEMA as FULL


_TITLES = {'root': 'Web 連携・送信', 'working': '処理中', 'quit': '入力をやめますか？',
           'weak': '推測されやすいコードです', 'code': 'スマホまたは PC で承認',
           'linked': '連携しました', 'options': '送信する範囲を選択', 'review': '送信項目の確認',
           'summary': '走行の要約  /  送信する値',
           'excerpt': '連続 GPS  /  切り出す区間', 'ghost': 'ゴーストを受信しました',
           'ghost_empty': '受信できるゴーストはありません',
           'confirm': '送信しますか？', 'done': '受領されました', 'error': '操作を完了できません',
           'reset': '本体の連携情報を消去しますか？', 'auto': '自動送信',
           'auto_confirm': '自動送信を有効にしますか？', 'auto_done': '自動送信を有効にしました',
           'exclude': 'この走行の自動送信', 'resend': '詳細で送り直す', 'resend_confirm': '送り直しますか？',
           'files': '記録ファイルの保存',
           'bulk': '送信済みの走行を詳細で送り直す',
           'bulk_done': '送り直しの結果', 'exists': 'Web に受領済みの走行です'}
# Who sees a run (dm_web_api.VISIBILITIES), as a way to send it, and the corner of the title.
SEEN_BY = {'private': '非公開', 'followers': 'フォロワーに公開', 'public': '全世界に公開'}
_CORNER = {'private': 'PRIVATE', 'followers': 'FOLLOWERS', 'public': 'PUBLIC'}
# Code entry: (prompt, title) per mode.
_ENTRY = {'migrate': (MIGRATE, 'Web 連携の移行'),
          'check': ('ロックコードを入力してください', 'ロックコードの確認'),
          'new': ('新しいロックコードを 6〜20 個で決めてください', 'ロックコードを決める'),
          'again': ('確認のため、もう一度同じ順に入力してください', 'ロックコードの確認入力')}
_LABEL = {'fix': '測位状態', 'satellites': '衛星数', 'speed_kmh': '速度', 'lat_deg': '緯度', 'lon_deg': '経度',
          'lon_g': '前後加速度', 'lat_g': '左右加速度', 'vert_g': '上下加速度', 'roll_dps': 'ロール',
          'pitch_dps': 'ピッチ', 'yaw_dps': 'ヨー', 'rpm': '回転数', 'coolant_c': '水温', 'oil_c': '油温',
          'intake_c': '吸気温', 'throttle_pct': 'スロットル', 'alt_msl_m': '高度', 'heading_deg': '方位',
          'hacc_m': '水平精度', 'pdop': 'PDOP', 'baro_kpa': '大気圧', 'map_kpa': '吸気圧', 'voltage_v': '電圧'}


def _label(channel):
    """The channel's name in the width of the review's column."""
    if channel in _LABEL:
        return _LABEL[channel]
    if channel not in VALUES:
        return channel.replace('_', ' ').upper()  # PID BC 6
    name = VALUES[channel].label.split('（')[0]
    return name if len(name) <= 6 else name[:5] + '…'


def _stride(receipt):
    """How the received run was thinned, from its receipt (lines before 0.7: unknown)."""
    if receipt is None or 'schema' not in receipt:
        return '不明'
    if receipt.get('kind') == 'summary':
        return '要約だけ'
    stride = receipt.get('stride')
    return '全行' if stride == 1 else f'{stride} 行に 1 行' if type(stride) is int else '不明'


# A replaced run stays with the people who see it now.
_RESEND = '公開範囲は変わりません。送り直しに同意しますか？'
_MODES = {'street': 'ストリート', 'circuit': 'サーキット', 'touge': '峠', 'drag': 'ドラッグ'}


def hints_line(review):
    """The mode and course hints sent with a v2 run, or ''."""
    hints = getattr(review, 'hints', None)
    if not hints:
        return ''
    modes = []
    for mode, _ in hints['mode']:
        if _MODES[mode] not in modes:
            modes.append(_MODES[mode])
    course = hints.get('course')
    route = course and ('自分のコース' if course['id'].startswith('own-') else course['id'])
    return 'モード ' + '・'.join(modes) + (f'  /  コース {route}' if route else '') + ' も送信'


def _size(review):
    parts = f'・{review.count} 分割' if getattr(review, 'parts', False) else ''
    return f'{review.size / 1048576:.2f} MiB{parts}'


def _additions(d, added, y):
    """What a resend adds: the short ones on one line, all channels on the next. Returns the next free y."""
    short = '  '.join('＋ ' + ADDITIONS[key] for key in added if key != 'channels')
    for line in (short, '＋ ' + ADDITIONS['channels'] if 'channels' in added else ''):
        if line:
            d.text(320, y, line, 'note', T.accent, 'center')
            y += 26
    return y


def _toggles(d, panel, y, locked=(False, False)):
    """Location and date; `locked`: already held by the Web, so they cannot be left out."""
    for (x, label, include), fixed in zip(((36, '緯度・経度', panel.position), (335, 'GPS 日時', panel.utc)), locked):
        d.text(x, y, label, 'jp', T.muted if fixed else T.text)
        if fixed:
            d.text(x + 240, y, '送る（固定）', 'note', T.muted, 'right')  # Already sent: it cannot be left out.
        else:
            d.text(x + 240, y, '送る' if include else '除外', 'jp', T.warn if include else T.cold, 'right')


# The recording's device ids, as the screen names them (the G sensor is G, as everywhere on screen).
_DEVICE = {'gps-1': 'GPS', 'imu-1': 'G', 'obd-1': 'OBD'}


def _courses(own):
    """自分のコース, as far as this handheld has them (dm_own)."""
    if own.courses:
        return f'自分のコース {len(own.courses)} 件を、サーキットの「コース選択」で選べます'
    if own.left_out:
        return '自分のコースは公道に近いため、本体では使えません'
    return '自分のコースは、Web の「連携の一覧」で渡すと本体で計れます'


def _run_date(stem):
    """racebox-20261215-214319-… as 2026/12/15 21:43, as the history lists it."""
    return f'{stem[8:12]}/{stem[12:14]}/{stem[14:16]} {stem[17:19]}:{stem[19:21]}'


def _private(d, value, y, face='small', color=T.text):
    image = getattr(d.f, face).render(value, True, color)
    box = image.get_rect(center=(320, y))
    d.s.blit(image, box)
    return box


_MODULE = 6  # Pixels of the screen (3.5 inches, 640 px) per module: read from a hand's width away.


def _qr(rows):
    """The code dark on white with its quiet zone, as every reader expects it: never in the screen's colours."""
    side = (len(rows) + 8) * _MODULE
    image = pg.Surface((side, side))
    image.fill((255, 255, 255))
    for r, row in enumerate(rows):
        for c, dark in enumerate(row):
            if dark:
                image.fill((0, 0, 0), ((c + 4) * _MODULE, (r + 4) * _MODULE, _MODULE, _MODULE))
    return image


def _pairing(d, panel, remaining):
    """The standard way: the QR code opens /device with the code; the owner compares the code there."""
    if panel.qr_image is None:
        panel.qr_image = _qr(panel.qr)
    d.s.blit(panel.qr_image, (24, 112))
    side = panel.qr_image.get_width()
    x = 24 + side + (614 - 24 - side) // 2 + 10
    d.text(x, 130, 'スマホで QR を読み取る', 'jp', T.text, 'center')
    d.text(x, 160, 'または次のアドレスを開いてコードを入力', 'note', T.muted, 'center')
    d.text(x, 188, LINK_URI.removeprefix('https://'), 'small', T.cold, 'center')
    image = d.f.medium.render(panel.code, True, T.accent)
    if image.get_width() > 614 - 24 - side - 16:
        width = 614 - 24 - side - 16
        image = pg.transform.smoothscale(image, (width, image.get_height() * width // image.get_width()))
    d.s.blit(image, image.get_rect(center=(x, 240)))
    d.text(x, 290, f'あと {remaining // 60}:{remaining % 60:02}', 'jp', T.text, 'center')
    d.text(x, 326, 'スマホにも同じコードが', 'note', T.text, 'center')
    d.text(x, 350, '出ているのを確かめて許可', 'note', T.text, 'center')
    d.text(320, 384, 'コードは他人に見せないでください', 'note', T.warn, 'center')
    d.text(320, 414, '許可すること：走行の送信・ゴーストの受け取り', 'note', T.muted, 'center')


def _review(d, panel):
    review, page = panel.review, panel.page
    d.text(24, 120, '機器   項目  /  単位', 'note', T.muted)
    d.text(324, 120, '点数 (欠測)', 'note', T.muted, 'right')
    d.text(614, 120, '開始  -  終了  /  秒', 'note', T.muted, 'right')
    for i, item in enumerate(review.ranges[page * PAGE:(page + 1) * PAGE]):
        y = 153 + 40 * i
        d.line(24, y + 19, 614, y + 19)
        d.text(24, y, _DEVICE[item.source], 'micro', T.cold)
        d.text(72, y, f'{_label(item.channel)}  {item.unit}', 'note')
        d.text(324, y, f'{item.count} ({item.missing})', 'label', T.text, 'right')
        d.text(614, y, f'{item.first / 1e9:.3f}  -  {item.last / 1e9:.3f}', 'label', T.text, 'right')
    sampling = ('全項目・全行' if review.schema == FULL else '全点' if review.stride == 1
                else f'{review.stride} 点ごと + 各項目の最終点')
    scope = '連続 GPS  /  間引きなし' if panel.excerpt else f'全期間  /  {sampling}'
    d.text(24, 358, scope, 'jp', T.accent)
    d.text(614, 358, f'{page + 1} / {ceil(len(review.ranges) / PAGE)}', 'small', T.accent, 'right')
    hints = hints_line(review)
    if hints:
        d.text(24, 392, hints, 'note', T.accent)
        d.text(24, 416, '走行 ID・連番・値・単位も送信。OBD の時刻は受信時刻で代用。', 'note', T.muted)
        return
    d.text(24, 392, '走行 ID・機器別名・区間・連番・値・単位・品質も送信', 'note', T.muted)
    note = ('元の連番・計測と受信の相対時刻を保持。欠測は補いません。' if panel.excerpt else
            '計測と受信は相対時刻。OBD の計測時刻は受信時刻で代用。')
    d.text(24, 416, note, 'note', T.muted)


def _summary(d, values, seen_by):
    fields = (('記録時間', 'duration_ms', 's'), ('速度の観測時間', 'observed_ms', 's'),
              ('移動時間', 'moving_ms', 's'), ('観測区間の距離', 'distance_m', 'm'),
              ('速度の取得元', 'speed_source', ''), ('最高水温', 'coolant_max_c', '°C'),
              ('最高油温', 'oil_max_c', '°C'))
    for i, (label, field, unit) in enumerate(fields):
        y = 122 + i * 33
        value = values[field]
        d.text(42, y, label, 'jp', T.muted)
        if value is None:
            d.text(592, y, '未取得', 'note', T.muted, 'right')
        else:
            if unit == 's':
                text = f'{value / 1000:.3f} s'
            else:
                text = f'{value} {unit}' if unit else value.upper()
            d.text(592, y, text, 'small', T.accent if field == 'distance_m' else T.text, 'right')
    d.line(24, 347, 614, 347)
    d.text(320, 372, f'この 7 項目と走行 ID だけを{seen_by}で送信', 'jp', T.accent, 'center')
    d.text(320, 406, '日時・位置・生データ・ラップは含みません', 'note', T.muted, 'center')


def _ghost(d, ghost):
    # A printable label may span 48 CJK characters. Keep it out of the shared texture cache.
    _private(d, ghost.name[:24], 131, 'jp', T.cold)
    if len(ghost.name) > 24:
        _private(d, ghost.name[24:], 158, 'jp', T.cold)
    minutes, ms = divmod(ghost.duration_ms, 60000)
    _private(d, f'{minutes}:{ms // 1000:02}.{ms % 1000:03}', 210, 'medium', T.accent)
    start = datetime.fromtimestamp(ghost.valid_from)
    end = datetime.fromtimestamp(ghost.expires_at)
    _private(d, f'{start:%m/%d %H:%M:%S}  -  {end:%m/%d %H:%M:%S}', 264, 'small')
    d.text(320, 300, '本体時刻  /  利用は指定のヒート内のみ', 'note', T.muted, 'center')
    d.text(320, 340, '未使用  /  CIRCUIT で選択してください', 'jp', T.text, 'center')
    d.text(320, 380, '本体のメモリのみ。期限切れ・アプリ終了で消去。', 'note', T.muted, 'center')
    d.text(320, 410, 'オフライン中の許可取り消しは次の受信で反映。', 'note', T.warn, 'center')


def _excerpt(d, panel):
    start = panel.start_s
    d.text(320, 128, '最初の GPS からの開始位置  /  分 : 秒', 'note', T.muted, 'center')
    d.text(320, 177, f'{start // 60:02}:{start % 60:02}', 'medium', T.accent, 'center')
    d.text(320, 227, f'左右 60 秒・上下 10 秒  /  最終開始 {panel.max_start // 60}:{panel.max_start % 60:02}',
           'note', T.text, 'center')
    d.text(320, 264, '最長 5 分・8,000 点まで。間引きなし、欠測を保持。', 'note', T.muted, 'center')
    for x, label, allowed in ((113, '位置', panel.position), (320, 'GPS 日時', panel.utc), (527, '速度', panel.include_speed)):
        d.text(x, 308, label + ('  許可' if allowed else '  除外'), 'jp', T.warn if allowed else T.cold, 'center')
    d.text(320, 353, '位置の許可が必要です。周回の検証には GPS 日時も必要。', 'note', T.text, 'center')
    d.text(320, 399, '受領後は「詳細で送り直す」で走行全体に置き換えられます。', 'note', T.warn, 'center')


def _auto(d, panel):
    current = panel.auto.choice
    for i, choice in enumerate(FORMATS):
        y = 116 + i * 40
        focus = i == panel.auto_cursor
        d.slab(36, y, 568, 34, T.accent if focus else T.card, 8)
        ink = T.bg if focus else T.text
        d.text(60, y + 17, LABELS[choice], 'jp', ink)
        if choice == current:
            d.text(580, y + 17, '設定中', 'note', ink, 'right')
    choice = FORMATS[panel.auto_cursor]
    d.text(320, 330, CONTENT[choice], 'note', T.cold if choice == 'off' else T.text, 'center')
    if choice in MAPLESS:
        d.text(320, 362, MAPLESS_NOTE, 'note', T.warn, 'center')
        d.text(320, 386, '受領済みの走行は手動の「詳細で送り直す」でだけ増やせます。', 'note', T.warn, 'center')
    else:
        d.text(320, 362, '形式は今後の自動送信すべてに適用。受領済みの走行は', 'note', T.warn, 'center')
        d.text(320, 386, '手動の「詳細で送り直す」でだけ増やせます。', 'note', T.warn, 'center')
    hint = panel.message or ('有効にするには先に「連携先の確認」で連携。オフはいつでも可。' if not panel.linked else
                             'A で連携先と送る内容を確認します。' if not panel.auto.on else
                             'サーキットの走行は、停車中なら終了 1 分後に送信。Y で 10 分後に戻せます' if panel.auto.quick else
                             'サーキットの走行も終了 10 分後に送信。Y で 1 分後にできます')
    d.text(320, 416, hint, 'note', T.warn if panel.message else T.muted, 'center')


def _hints_note(position):
    """The hints sent with every run, where no single run is reviewed first (auto-send, bulk resend)."""
    return '記録時のモード' + ('とコース' if position else '') + 'も送信（記録にある場合）'


def _auto_confirm(d, panel, center):
    choice = panel.auto_choice
    # One note line every 26 px below the account: eight lines at most, all above the key bar.
    lines = [(CONTENT[choice], T.text)]
    if panel.files_said:
        lines.append(('記録ファイルもそのまま Web に保存します（見られるのは本人だけ）', T.warn))
    center(233, f'{LABELS[choice]}  /  {SEEN_BY[panel.visibility]}', 'jp', T.accent if panel.visibility == 'private' else T.warn)
    lines.append((f'両カードの未送信 {panel.auto_count} 件と今後の走行：終了 {GRACE // 60} 分'
                  f'（サーキット {CIRCUIT_GRACE // 60} 分）後に送信', T.text))
    if choice != 'summary' and panel.device.supports_v2:  # The hints go with glt.device-recording/2.
        lines.append((_hints_note(choice in ('position', 'full')), T.accent))
    by_hand = '受領済みの走行は手動の「詳細で送り直す」でだけ増やせます'
    lines += [(MAPLESS_NOTE, T.crit) if choice in MAPLESS else (by_hand, T.warn),
              ('本体をなくしたら Web の「連携の一覧」で解除してください', T.warn),
              ('Web の「連携の一覧」で、この端末の自動送信だけを止めることもできます', T.muted)]
    if choice in MAPLESS:
        lines.append((by_hand, T.muted))
    for i, (line, ink) in enumerate(lines):
        center(262 + 26 * i, line, 'note', ink)


def _files(d, panel, center):
    """記録ファイルの保存: what goes, how it stands, and what may be changed."""
    files = panel.auto.files
    on = files.on
    d.text(36, 124, '記録ファイルもそのまま Web に保存する', 'jp')
    d.text(604, 124, 'する' if on else 'しない', 'jp', T.accent if on else T.cold, 'right')
    center(160, '走った場所・日時・全部の項目が入っています。見られるのは本人だけです', 'note', T.warn)
    center(188, '位置と日時を入れて送った走行だけ。走行が届いた後に、続けて送ります', 'note')
    if panel.tethered:
        center(214, 'この Wi-Fi はスマホの回線のようなので、今は送りません', 'note', T.crit)
    else:
        center(214, '記録していない時に、Wi-Fi でだけ送ります（スマホの回線では送りません）', 'note')
    center(240, '4 時間の走行で最大約 30 MB。Web の空きがなくなると止まります', 'note')
    d.line(24, 266, 614, 266)
    ink = T.text if on else T.muted
    d.text(36, 294, f'保存を終えた走行を {KEEP_DAYS} 日後に本体から消す', 'jp', ink)
    d.text(604, 294, 'する' if on and files.delete else 'しない', 'jp', T.warn if on and files.delete else T.cold, 'right')
    center(328, '本体をなくした時に、走った場所を読まれにくくなります', 'note', T.muted)
    center(354, '消した走行は、本体の履歴と統計からも消えます。Web には残ります', 'note', T.warn if on else T.muted)
    said = (panel.message or ('送信中  {} / {} ファイル'.format(*files.progress) if on and files.progress else
                              FILES_FULL if on and files.full else ''))
    center(398, said, 'note', T.warn if panel.message or files.full else T.accent)


def _rows(panel):
    """(label, value, A action) for each root item, in the panel's order."""
    linked = panel.linked
    rows = {'link': ('連携先の確認', '連携済み' if linked else '未連携', '連携先を確認' if linked else 'コードを発行'),
            'send': (('この走行を新しく送信', '別の連携先へ。通常は不要', '内容を選ぶ') if panel.received is not None
                     else ('この走行を送信', '要約・詳細・連続 GPS', '内容を選ぶ')),
            'resend': ('詳細で送り直す', '受領済みの走行を置き換え', '内容を選ぶ'),
            'resend_all': ('送信済みの走行を詳細で送り直す', '手動・まとめて', '選ぶ'),
            'probe': ('Web の対応を確認', '送り直せるか確かめる', '確認'),
            'auto': ('自動送信', LABELS[panel.auto.choice], '形式を選ぶ'),
            'sync': ('今すぐ同期', '終了した走行を今すぐ送信' if panel.auto.on else 'オンにすると使えます',
                     '同期' if panel.auto.on else '自動送信を先に'),
            'exclude': ('この走行の自動送信', '対象' if panel.excluded is None else
                        'しない' if panel.excluded == 'owner' else '不可', '切り替え'),
            'ghost': ('ゴースト受信', 'Web で割り当てた 1 ヒート', '受信'),
            'code': ('ロックコードを変更' if panel.coded else 'ロックコードを設定', '設定済み' if panel.coded
                     else '未設定（任意）', '変更' if panel.coded else '設定'),
            'uncode': ('ロックコードを外す', '', '外す')}
    return [rows[item] for item in panel.items]


def _root(d, panel):
    if panel.session:
        _private(d, panel.session.name, 120, 'label', T.muted)
    top = 146 if panel.session else 116
    rows = _rows(panel)
    step = 50 if len(rows) <= 4 else 38 if len(rows) <= 6 else 33  # Up to seven rows above the status lines.
    for i, (label, value, _) in enumerate(rows):
        y = top + i * step
        focus = i == panel.cursor
        ink = T.bg if focus else T.text
        d.slab(24, y, 590, step - 6, T.accent if focus else T.card, 8)
        d.text(46, y + step // 2 - 3, label, 'jp', ink)
        d.text(592, y + step // 2 - 2, value, 'note', ink if focus else T.muted, 'right')
    low = max(0, top + len(rows) * step + 18 - 340)  # Status lines move down under a long list.
    status, trouble = panel.auto.status
    if panel.session and panel.held_in_full and panel.excluded != 'gone':
        status, trouble = 'Web に詳細で送信済み', False
    elif panel.session and panel.excluded:
        status = 'この走行は自動送信しません' if panel.excluded == 'owner' else '自動送信不可  /  ' + BLOCKED[panel.excluded]
        trouble = panel.excluded != 'owner'
    if status:
        d.text(320, 340 + low, f'{status}  /  {LABELS[panel.auto.choice]}' if not panel.session else status,
               'note', T.warn if trouble else T.cold, 'center')
    elif not panel.session:
        d.text(320, 340 + low, '連携だけでは送信しません。自動送信はオフ。', 'note', T.muted, 'center')
    if not low:
        d.text(320, 372, '走行中は助手席の方が操作してください。', 'note', T.text, 'center')
    d.text(320, 404 + low // 2, panel.message or ('本体をなくしたら Web の「連携の一覧」で知らせてください' if panel.tells_lost else
                                                  '本体をなくしたら Web の「連携の一覧」で解除してください'), 'note',
           T.warn if panel.message else T.cold, 'center')
    keys = [('B', '戻る'), ('↑↓', '項目'), ('A', _rows(panel)[panel.cursor][2])]
    if panel.saved:
        keys.append(('X', '連携情報を消去'))
    return keys


def draw(d, panel, tabs=None):
    state = panel.screen
    seen_by = SEEN_BY[panel.visibility or 'private']
    seen_ink = T.accent if panel.visibility in (None, 'private') else T.warn
    d.s.fill(T.bg)
    d.slab(-15, 0, 228, 44, T.accent, 16)
    d.text(18, 21, 'KISEKI   /   WEB', 'title', T.bg)
    d.text(LEFT_OF_CARD, 23, HOST, 'label', T.muted, 'right')  # The status bar to its right.
    if state == 'root' and tabs:
        tabs()
    else:
        # Code entry names its purpose (set, check, migrate) in place of the general title.
        d.text(24, 73, _ENTRY[panel.mode][1] if state == 'entry' else f'{seen_by}で送信しますか？' if state == 'confirm'
               else _TITLES[state], 'jp', T.accent)
        corner = ([] if panel.visibility is None else [_CORNER[panel.visibility]]) + ['AUTO' if panel.auto.on else 'MANUAL']
        d.text(614, 73, '   /   '.join(corner), 'micro', T.muted, 'right')
        d.line(24, 99, 614, 99)
    d.line(0, 437, 639, 437)
    keys = [('B', '中止')]

    def center(y, text, face='jp', color=T.text):
        d.text(320, y, text, face, color, 'center')

    def account():
        _private(d, panel.target.handle, 137, 'jp', T.cold)
        _private(d, panel.target.vehicle, 172, 'label')
        until = panel.target.expires.astimezone()
        center(204, f'車両 ID  /  使わなければ {until:%Y-%m-%d} に切れます' if panel.renews else
               f'車両 ID  /  連携期限 {until:%Y-%m-%d %H:%M}', 'note', T.muted)

    if state == 'root':
        keys = _root(d, panel)
    elif state == 'entry':
        prompt = _ENTRY[panel.mode][0]
        migrate = panel.mode == 'migrate'
        if migrate:
            # Two lines each: the old code once, or leaving it (B, then X erases and pairs again).
            head, _, tail = prompt.partition('、')
            center(122, head + '、')
            center(155, tail)
        else:
            center(139, prompt)
        center(190 if migrate else 179, 'U 上 D 下 L 左 R 右  /  A X Y R1 L2 R2 はそのボタン', 'note', T.muted)
        n = len(panel.input)
        center(245 if migrate else 240, f'{n:02}', 'medium', T.accent)
        for i in range(20):
            d.slab(44 + i * 27 + (i // 4) * 5, 285 if migrate else 307, 23, 11, T.accent if i < n else T.track, 3)
        center(311 if migrate else 345, '入力したボタンは表示しません。20 個目で自動的に決定', 'note', T.muted)
        if migrate:
            center(344, '入力しない場合は B で戻り、X で連携をやり直せます', 'note', T.cold)
            center(372, '（ロックは使いません）', 'note', T.cold)
        center(407 if migrate else 380, panel.message if panel.message != prompt else '', 'note', T.warn)
        keys = [('B', ('戻る' if migrate else '中止') + '（コードには使えません）'),
                ('L1', '1 つ削除'), ('SELECT', '決定')]
    elif state == 'quit':
        center(200, '入力をやめますか？')
        center(250, f'入力した {len(panel.input)} 個は消えます' if panel.input else '最初に入力したコードは消えます', 'note',
               T.muted)
        center(300, 'Y はい  /  B 続ける', 'jp', T.accent)
        keys = [('B', '続ける'), ('Y', 'やめる')]
    elif state == 'weak':
        center(170, '推測されやすいコードです', 'jp', T.warn)
        center(214, '短い（10 個未満）か、使うボタンが 2 種類以下です', 'note')
        center(262, '本体をなくしたら Web の「連携の一覧」で解除してください', 'note', T.warn)
        center(300, 'このままでよければ Y、選び直すなら B', 'note', T.muted)
        keys = [('B', '選び直す'), ('Y', 'このコードにする')]
    elif state == 'working':
        center(206, {'link': 'Web に接続中', 'migrate': '連携情報を移行中', 'check': 'ロックコードを確認中',
                     'lockcode': 'ロックコードを保存中', 'prepare': '記録を確認中',
                     'summary': '本体で要約を作成中', 'ghost': 'ゴーストを受信中', 'excerpt': 'GPS 区間を確認中',
                     'send': f'{seen_by}で送信中', 'reset': '連携情報を消去中', 'auto': '連携先を確認中',
                     'enable': '自動送信を設定中', 'auto_off': '自動送信を停止中',
                     'exclude': '自動送信の対象を変更中', 'bulk': '詳細で送り直し中'}[panel.message])
        center(271, 'Wi-Fi が必要です' if panel.message in ('link', 'send', 'ghost', 'auto', 'bulk')
               else '本体で処理しています', 'note', T.cold)
        if panel.step:  # Which run, and how far it is (the body made, sent, the Web confirming).
            stem, step, fraction = panel.step
            center(150, f'{_run_date(stem)} の走行', 'note', T.text)
            center(340, {'encode': f'データを作成中  {int(fraction * 100)}%', 'upload': f'送信中  {int(fraction * 100)}%',
                         'confirm': 'Web で確認中'}[step], 'jp', T.accent)
        if panel.message == 'bulk' and panel.progress:
            center(306, '{} / {} 件'.format(*panel.progress), 'jp', T.accent)
        wait = ceil(panel.busy_until - monotonic())
        if wait > 0:
            center(240, CROWDED if panel.crowded else BUSY, 'note', T.warn)
            center(306 if panel.message != 'bulk' else 374,
                   f'{wait} 秒後に自動でやり直します' if panel.crowded else f'{wait} 秒後に再送', 'note', T.cold)
        if panel.message in ('send', 'bulk'):
            center(404, '操作がすでに完了している場合、取り消せません。', 'note', T.warn)
        if panel.message in LOCAL:
            keys = []  # Never cancelled: B would only hide what is done (see dm_web.LOCAL).
    elif state == 'code':
        remaining = max(0, ceil(panel.deadline - monotonic()))
        if remaining and panel.qr:
            _pairing(d, panel, remaining)
        elif remaining:
            center(136, URI, 'small')
            _private(d, panel.code, 211, 'medium', T.accent)
            center(275, f'{remaining // 60}:{remaining % 60:02}', 'value')
        if not panel.qr:
            center(336, '端末とアカウントを確認し、車両を選んで承認')
            center(374, 'KISEKI   /   RG40XX H   /   sessions:write', 'label', T.cold)
            center(407, 'コードは他人に見せないでください。', 'note', T.warn)
    elif state == 'linked':
        account()
        if panel.device.supports_courses and panel.auto.own is not None:
            center(236, _courses(panel.auto.own), 'note', T.cold)
        center(268, '連携完了。走行は送信していません。', 'jp', T.accent)
        if panel.device.visibility is not None:
            center(296, f'新しい走行は「{seen_by}」で送ります（Web の設定）', 'note', seen_ink)
        center(326, f'前の連携先の走行 {panel.others} 件は、自動では送りません' if panel.others else
               '履歴で保存済みの走行を選び、Y で手動送信。', 'note', T.warn if panel.others else T.text)
        keys = [('A', '戻る')]
        if panel.device.supports_ghost and panel.ghost is not None:
            center(365, 'Web で別途許可したゴーストを 1 件受信できます。', 'note', T.cold)
            center(402, '受信を開始すると以前のゴーストは消えます。', 'note', T.warn)
            keys.append(('X', 'ゴースト受信'))
        else:
            center(365, '解除は Web の「連携の一覧」から。走行履歴は残ります。', 'note', T.muted)
    elif state == 'ghost':
        _ghost(d, panel.ghost)
        keys = [('A', '戻る')]
    elif state == 'auto':
        _auto(d, panel)
        keys = [('B', '戻る'), ('↑↓', '選択'), ('X', '記録ファイル'), *([('Y', 'サーキット')] if panel.auto.on else []),
                ('A', '停止する' if panel.auto_cursor == 0 else '確認へ')]
    elif state == 'exclude':
        _private(d, panel.session.name, 140, 'label', T.muted)
        excluded = panel.excluded
        center(192, '自動送信の対象' if excluded is None else '自動送信しない' if excluded == 'owner'
               else '自動送信不可  /  ' + BLOCKED[excluded], 'jp', T.accent if excluded in (None, 'owner') else T.warn)
        on = panel.auto.on
        center(236, f'自動送信  {LABELS[panel.auto.choice]}' if on else '自動送信  オフ', 'note',
               T.text if on else T.muted)
        sooner = f'（サーキットは {CIRCUIT_GRACE // 60} 分）' if panel.auto.quick else ''
        center(276, f'自動送信は記録の終了から {GRACE // 60} 分{sooner}待ってから送ります。', 'note')
        center(304, '別の形式で送るなら、その前に B で戻り A から手動で送信。', 'note')
        center(342, '受領後に増やすには手動の「詳細で送り直す」。', 'note', T.warn)
        center(380, '「自動送信しない」は手動の送信には影響しません。', 'note', T.muted)
        keys = [('B', '戻る'), ('A', '自動送信しない' if panel.excluded is None else '自動送信する')]
    elif state == 'auto_confirm':
        account()
        _auto_confirm(d, panel, center)
        keys.append(('A', '同意して有効化'))
    elif state == 'files':
        _files(d, panel, center)
        keys = [('B', '戻る'), ('A', '保存しない' if panel.auto.files.on else '保存する')]
        if panel.auto.files.on:
            keys.insert(1, ('Y', '消さない' if panel.auto.files.delete else '消す'))
        if panel.tethered:
            keys.insert(1, ('X', 'この Wi-Fi でも送る'))
    elif state == 'auto_done':
        account()
        center(250, LABELS[panel.auto.choice], 'jp', T.accent)
        center(300, '保存を終えた未送信の走行を、古い順に 1 件ずつ送ります。', 'note')
        center(336, '状況は走行履歴の下部に表示。オフは「自動送信」からいつでも。', 'note', T.muted)
        center(380, '紛失時はすぐ Web の「連携の一覧」で解除してください。', 'note', T.warn)
        keys = [('A', '戻る')]
    elif state == 'ghost_empty':
        center(185, '有効なヒートがありません。', 'jp', T.warn)
        center(242, 'Web で受信許可とヒートの期限を確認してください。', 'note')
        center(307, '本体にゴーストは残っていません。', 'note', T.muted)
        keys = [('A', '戻る')]
    elif state == 'excerpt':
        _excerpt(d, panel)
        keys += [('X', '位置'), ('Y', 'GPS 日時'), ('L1', '速度')]
        if panel.position:
            keys.append(('A', '区間を確認'))
    elif state in ('options', 'confirm'):
        account()
        _private(d, panel.session.name, 239, 'label', T.muted)
        if state == 'options' and panel.device.supports_summary:
            for x, label, selected in ((36, '左  /  要約のみ', panel.summary), (326, '右  /  詳細', not panel.summary)):
                d.slab(x, 262, 278, 40, T.accent if selected else T.track)
                d.text(x + 139, 282, label, 'jp', T.bg if selected else T.muted, 'center')
            keys.append(('左右', '形式'))
        elif state == 'options':
            center(282, 'Web は要約未対応  /  詳細または連続 GPS', 'jp', T.warn)
        elif panel.summary:
            center(282, f'要約のみ  /  {seen_by}', 'jp', seen_ink)
        elif panel.excerpt:
            center(282, f'連続 GPS  /  {panel.excerpt_window}  /  速度{"あり" if panel.include_speed else "なし"}',
                   'note', T.accent)
        else:
            review = panel.review
            center(282, f'詳細  /  {len(review.ranges)} 項目  /  GPS 日時 {review.utc_count} 点  /  {_size(review)}',
                   'note', T.accent)
            if state == 'confirm' and hints_line(review):
                center(304, hints_line(review), 'note', T.accent)
        if panel.summary:
            center(327, '日時・位置・生データ・ラップは含みません', 'note')
        else:
            for x, label, include in ((36, '緯度・経度', panel.position), (335, 'GPS 日時', panel.utc)):
                d.text(x, 327, label, 'jp')
                d.text(x + 240, 327, '許可' if include else '除外', 'jp', T.warn if include else T.cold, 'right')
        center(367, MAPLESS_NOTE if state == 'options' and not panel.position else
               '受領後に内容を増やすには「詳細で送り直す」', 'note', T.warn)
        if state == 'options':
            center(407, 'R1 で間引きのない GPS 区間を選択できます。', 'note', T.muted)
            if not panel.summary:
                keys += [('X', '位置'), ('Y', '日時')]
            keys += [('R1', '連続 GPS'), ('A', '要約を確認' if panel.summary else '詳細を確認')]
        else:
            center(407, '上記の車両への非公開送信に同意しますか？' if seen_by == '非公開' else
                   f'{seen_by}で送ることに同意しますか？', 'jp', T.text if seen_by == '非公開' else T.warn)
            keys.append(('A', '同意して送信'))
    elif state == 'summary':
        _summary(d, panel.review.summary, seen_by)
        keys.append(('A', '最終確認へ'))
    elif state == 'review':
        _review(d, panel)
        keys += [('←', '前の項目'), ('→', '最後へ'), ('A', '次へ')]
    elif state == 'resend':
        account()
        _private(d, panel.session.name, 236, 'label', T.muted)
        center(262, f'前回の送信  {_stride(panel.received)}', 'note', T.muted)
        _toggles(d, panel, 292, held(panel.received))
        added = panel.resend_adds()
        if added:
            _additions(d, added, 326)
        else:
            center(337, 'この範囲では増えるものがありません', 'note', T.warn)
        if panel.message:
            center(394, panel.message, 'note', T.warn)
        keys += [('X', '位置'), ('Y', '日時')] + ([('A', '内容を確認')] if added else [])
    elif state == 'resend_confirm':
        account()
        review = panel.review
        center(230, f'{len(review.ranges)} 項目  /  GPS 日時 {review.utc_count} 点  /  {_size(review)}', 'note', T.accent)
        new = '全行' if review.stride == 1 else f'{review.stride} 行に 1 行'
        center(256, f'標本の間隔  {_stride(panel.received)} → {new}', 'note')
        y = _additions(d, panel.resend_adds(), 282)  # At most two lines.
        if hints_line(review):
            center(y, hints_line(review), 'note', T.accent)
        center(362, 'Web の同じ走行を置き換えます。表題・メモは変わりません', 'note', T.warn)
        center(404, _RESEND if panel.device.visibility is not None else '上記の車両への非公開送信に同意しますか？', 'jp')
        keys.append(('A', '同意して送り直す'))
    elif state == 'bulk':
        # One screen from entry to start: how many, what goes, and that nothing is duplicated.
        account()
        runs = panel.bulk_runs()
        center(238, f'{len(runs)} 件を詳細で送り直します（受領済み {len(panel.bulk)} 件のうち）' if runs
               else f'送り直せる走行はありません（受領済み {len(panel.bulk)} 件）', 'jp', T.accent if runs else T.warn)
        _toggles(d, panel, 276)
        center(312, 'Web の同じ走行を置き換えます。重複して増えることはありません', 'note')
        center(338, _hints_note(panel.position) if panel.device.supports_v2
               else '全項目・全行は Web が対応している場合だけ送ります', 'note', T.accent if panel.device.supports_v2 else T.muted)
        center(366, '走行中は助手席の方が操作してください', 'note', T.text)
        if runs:
            center(404, _RESEND if panel.device.visibility is not None else '上記の車両への非公開送信に同意しますか？', 'jp')
        keys += [('X', '位置'), ('Y', '日時')] + ([('A', '同意して送り直す')] if runs else [])
    elif state == 'bulk_done':
        done, failed, reason = panel.outcome
        center(190, f'送り直し {done} 件・失敗 {failed} 件', 'jp', T.warn if failed else T.accent)
        if reason:
            center(246, reason, 'note', T.warn)
        center(300, 'Web で履歴を再読込してください。', 'note')
        keys = [('A', '戻る')]
    elif state == 'exists':
        center(166, 'Web に受領済みの走行です', 'jp', T.accent)
        _private(d, panel.receipt['id'], 220, 'label')
        center(268, '前の連携で受け取った走行です。新しい走行は作りません。', 'note')
        center(304, '「詳細で送り直す」で置き換えられます。', 'note', T.text)
        if not panel.recorded:
            center(340, '本体の履歴に送信済みを記録できませんでした', 'note', T.warn)
        keys = [('A', '戻る')]
    elif state == 'done':
        if panel.receipt.get('replaced'):
            center(166, '同じ走行を置き換えました' if not panel.receipt['duplicate'] else '置き換え済みの記録です',
                   'jp', T.accent)
        else:
            center(166, '受領済みの記録です' if panel.receipt['duplicate'] else '1 件を受領しました', 'jp', T.accent)
        _private(d, panel.receipt['id'], 233, 'label')
        if panel.excerpt:
            center(268, f'区間のみ  /  {panel.excerpt_window}', 'note', T.accent)
        center(309, 'Web で履歴を再読込してください。' if panel.recorded
               else '本体の履歴に送信済みを記録できませんでした', 'jp' if panel.recorded else 'note',
               T.text if panel.recorded else T.warn)
        now = panel.receipt.get('visibility', 'private')
        center(341, f'公開範囲：{SEEN_BY[now]}', 'note', T.text if now == 'private' else T.warn)
        center(370, 'PB・ランキング対象外', 'note', T.muted)
        keys = [('A', '戻る')]
    elif state == 'reset':
        own = panel.auto.own is not None and panel.auto.own.courses
        erased = f'本体の連携情報{"と自分のコース" if own else ""}を消去します。元に戻せません。'
        if panel.renews:
            center(152, 'Web との連携を解除します', 'jp', T.warn)
            center(209, 'Wi-Fi があれば、Web 側もここで解除します。', 'note')
            center(278, erased, 'note')
            center(316, 'つながらない時は、Web の「連携の一覧」で解除してください。', 'note')
        else:
            center(152, '先に Web の「連携の一覧」から旧連携を解除してください', 'jp', T.warn)
            center(209, URI, 'small')
            center(278, erased, 'note')
            center(316, 'この操作だけでは Web 側の権限を解除できません。', 'note')
        center(363, '走行記録は削除されません。', 'note', T.muted)
        center(400, 'Y で消去。X・B で中止。', 'note', T.warn)
        keys = [('B', '中止'), ('Y', '解除して消去' if panel.renews else '解除を確認し、本体から消去')]
    elif state == 'error':
        center(174, panel.message, 'jp', T.warn)
        if panel.message == LEGACY_REQUIRED:
            center(242, '対応版の Web に更新後、再接続してください。', 'note')
            center(282, '旧版では車速が 0 km/h と測定できる場合のみ通信できます。', 'note', T.muted)
        elif panel.message == GHOST_REQUIRED:
            center(242, '新しい形式に対応した Web からのみ受信できます。', 'note')
            center(282, '連携と走行の送信はそのまま使えます。', 'note', T.muted)
        elif panel.message == VISIBILITY_CHANGED:
            center(242, 'まだ送っていません。もう一度送信を選ぶと、いまの設定で確認します。', 'note')
        elif panel.message == CROWDED:
            center(242, 'しばらく待ってから、もう一度「連携」を選んでください。', 'note')
        elif panel.message != CONFLICT:  # Its own message says what to do instead.
            center(242, 'Web で連携と履歴を確認してからやり直してください。', 'note')
            center(282, '受領不明時は同じ連携・同じ内容でのみ再送。', 'note', T.muted)
        wait = ceil(panel.device.retry_at - monotonic())
        if wait > 0:
            center(357, f'{wait} 秒後に再操作できます', 'jp', T.cold)
        keys = [('A', '戻る')]
    d.keys(keys)
