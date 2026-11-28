# -*- coding: utf-8 -*-
"""t_45eda27c 靜態報告唯讀 viewer（卡：門戶收攏；ARCH 案 §5／D-261127-2）。

:5000 單一門戶收攏的靜態報告入口：``/reports/<ns>`` 列舉、
``/reports/<ns>/<fid>`` 唯讀呈現。檔案不搬，來源倉原地直讀。

紅欄＝零任意路徑讀取，四層防線（釘選測
tests/test_t45eda27c_reports_viewer.py 全鏈釘死）：

1. 命名空間白名單硬編（``REPORT_ROOTS``，非白名單 ns 一律 404）；
2. fid 解析後 realpath 必在該 ns root  realpath 內（``..``、絕對路徑、
   反斜線、NUL、符號連結逃脫全部拒絕）；
3. 副檔名白名單（靜態文件型別，二進位執行檔類拒絕）；
4. 全部路由登入限（``policy_required(is_authenticated_user)``）。

安全邊界披露：靜態 html 以 text/html inline 呈現＝「能寫報告倉者可在
登入後頁面執行腳本」——報告檔來源全為本機受治理倉庫（非任何匿名可寫
輸入），且入口已登入限，風險封閉於受信內容域；如需更嚴可後續棒改
Content-Disposition 下載語意，本棒不改設計。

快取：send_file(max_age=0)＋no-store，報表重建即見新版。
"""
from __future__ import annotations

import os
import posixpath
from pathlib import Path

from flask import Blueprint, abort, render_template_string, send_file

from funlab.core.auth import policy_required
from funlab.core.policy import is_authenticated_user

BLUEPRINT_NAME = 'reports'

# 命名空間白名單（硬編＝紅欄防任意路徑；來源盤點＝ARCH 案 §5 表，2026-11-27）。
# 根路徑可用環境變數覆蓋（部署拓撲變更時免改碼）；預設＝本機標準工作區。
_WS = Path(os.environ.get('FUND13_WS_ROOT',
                          str(Path.home() / 'workspaces' / 'fund13')))
_KB = Path(os.environ.get('KB_DIR', str(Path.home() / 'kb' / 'fund13')))

REPORT_ROOTS: dict[str, Path] = {
    'quantanlys-reports': _WS / 'finfun-quantanlys' / 'reports',
    'quantanlys-docs': _WS / 'finfun-quantanlys' / 'docs' / 'reports',
    'quantanlys-artifacts': _WS / 'finfun-quantanlys' / 'artifacts',
    'finfun-artifacts': _WS / 'finfun' / 'artifacts',
    'factorlab-artifacts': _WS / 'factor-lab' / 'artifacts',
    'kb-dev-reports': _KB / 'dev' / 'reports',
}

# 副檔白名單：靜態報告文件型別（執行檔／未知二進位一律拒絕）。
ALLOWED_SUFFIXES = frozenset({
    '.html', '.htm', '.pdf', '.md', '.txt', '.log',
    '.json', '.csv', '.tsv', '.xml', '.yaml', '.yml',
    '.png', '.jpg', '.jpeg', '.gif', '.svg',
})

# text/* 呈現（inline 檢視語意，非下載）
_TEXT_MIMES = {
    '.html': 'text/html; charset=utf-8',
    '.htm': 'text/html; charset=utf-8',
    '.md': 'text/plain; charset=utf-8',
    '.txt': 'text/plain; charset=utf-8',
    '.log': 'text/plain; charset=utf-8',
    '.json': 'text/plain; charset=utf-8',
    '.csv': 'text/plain; charset=utf-8',
    '.tsv': 'text/plain; charset=utf-8',
    '.xml': 'text/plain; charset=utf-8',
    '.yaml': 'text/plain; charset=utf-8',
    '.yml': 'text/plain; charset=utf-8',
}

# 列舉頁安全上限（防巨型 artifacts 目錄拖垮請求）
_LISTING_CAP = 2000

_INDEX_TMPL = """<!doctype html><html><head><meta charset="utf-8">
<title>Reports</title></head><body>
<h1>靜態報告 viewer</h1><ul>
{% for ns, exists in roots %}
  <li>{% if exists %}<a href="/reports/{{ ns }}">{{ ns }}</a>
  {% else %}<s>{{ ns }}</s>（root 不存在）{% endif %}</li>
{% endfor %}</ul></body></html>"""

_LISTING_TMPL = """<!doctype html><html><head><meta charset="utf-8">
<title>Reports / {{ ns }}</title></head><body>
<h1>{{ ns }}</h1><ul>
{% for rel in files %}
  <li><a href="/reports/{{ ns }}/{{ rel }}">{{ rel }}</a></li>
{% endfor %}</ul>
{% if truncated %}<p>（已截斷：超過 {{ cap }} 檔）</p>{% endif %}
</body></html>"""


def _resolve_report_path(ns: str, fid: str) -> Path | None:
    """白名單＋containment＋副檔守衛。通過回絕對 Path，任何违规回 None。"""
    root = REPORT_ROOTS.get(ns)
    if root is None:
        return None
    if '\x00' in fid or '\\' in fid:
        return None
    # 語意正規化（折 '..'／雙斜線），containment 仍以 realpath 終判
    norm = posixpath.normpath('/' + fid).lstrip('/')
    if not norm or norm == '.':
        return None
    try:
        real_root = root.resolve()
        real = (root / norm).resolve()
    except OSError:
        return None
    if real != real_root and real_root not in real.parents:
        return None
    if not real.is_file():
        return None
    if real.suffix.lower() not in ALLOWED_SUFFIXES:
        return None
    return real


def create_reports_viewer_blueprint() -> Blueprint:
    """唯讀 viewer blueprint（url_prefix=/reports）。"""
    bp = Blueprint(BLUEPRINT_NAME, __name__, url_prefix='/reports')

    @bp.route('/')
    @policy_required(is_authenticated_user)
    def reports_index():
        rows = [(ns, ROOT.is_dir()) for ns, ROOT in REPORT_ROOTS.items()]
        return render_template_string(_INDEX_TMPL, roots=rows)

    @bp.route('/<ns>')
    @policy_required(is_authenticated_user)
    def reports_listing(ns):
        root = REPORT_ROOTS.get(ns)
        if root is None or not root.is_dir():
            abort(404)
        files: list[str] = []
        truncated = False
        for p in sorted(root.rglob('*')):
            if p.is_file():
                files.append(str(p.relative_to(root).as_posix()))
                if len(files) >= _LISTING_CAP:
                    truncated = True
                    break
        return render_template_string(_LISTING_TMPL, ns=ns, files=files,
                                      truncated=truncated, cap=_LISTING_CAP)

    @bp.route('/<ns>/<path:fid>')
    @policy_required(is_authenticated_user)
    def reports_file(ns, fid):
        target = _resolve_report_path(ns, fid)
        if target is None:
            abort(404)
        mimetype = _TEXT_MIMES.get(target.suffix.lower())
        return send_file(target, mimetype=mimetype, max_age=0)

    return bp
