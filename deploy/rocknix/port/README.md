# KISEKI Drive Logger

A drive logger and lap timer for handhelds: https://kiseki-linux.teraren.com

Copy `KISEKI.sh` and the folder `kiseki` into the `ports` folder of the handheld, connect it to Wi-Fi, and start
KISEKI from PORTS. The first start fetches Python and pygame-ce once (about 25 MB). For a handheld without a network,
put the runtime file from the site, `<SHA-256>.squashfs`, into the folder `kiseki` before the first start.

From then on the app updates itself (設定 → 情報 → アプリの更新). Your settings and recordings are not in this folder.

| Button | Action |
|--|--|
| SELECT | Menu |
| L1 / R1 | Driving mode |
| L2 / R2 | Panel |
| L2 + R2, 1 second | Start, pause or go on recording |
| L2 + R2, 3 seconds | End the recording |
| Y | Settings |
| START | Quit |

By [@suisupokun](https://x.com/suisupokun). Free software under the GNU General Public License, version 3 or later, without
any warranty: `kiseki/licenses/GPL-3.0.txt`. If you pass on a modified version, say that you changed it
and give it a name other than KISEKI or @suisupokun: see the additional terms in `kiseki/licenses/NOTICE.txt`, which also
lists the parts and data by others.
