# -*- coding: utf-8 -*-
"""t_45eda27c 門戶收攏·靜態報告唯讀 viewer 釘選測（紅先行）。

紅欄（卡面）：零任意路徑讀取＝命名空間白名單硬編＋解析後 realpath 必在
root 內＋副檔白名單＋符號連結逃脫必拒。全部 viewer 路由＝登入限。
設計定案見 WORKSTATE（卡工作區）：Blueprint `/reports`、`/reports/<ns>`、
`/reports/<ns>/<path:fid>`＋REPORT_ROOTS 常數可 monkeypatch＋send_file 零快取。

跑法（funlab-flaskr worktree，倉 .venv）：
    python -m pytest tests/test_t45eda27c_reports_viewer.py -rfE
"""
from __future__ import annotations

import pytest
from flask import Flask


# ---------------------------------------------------------------------
# mini harness（比照倉內慣例：裸 Flask＋LoginManager 樁，零 DB）
# ---------------------------------------------------------------------
class _U:
    is_active = True

    def __init__(self, auth=True):
        self.is_authenticated = auth
        self.is_anonymous = not auth


def _viewer_app(monkeypatch, roots, authed=True):
    import funlab.flaskr.reports_viewer as rv
    monkeypatch.setattr(rv, 'REPORT_ROOTS', roots)
    app = Flask(__name__)
    app.config['SECRET_KEY'] = 't45eda27c-viewer-test'
    app.config['WTF_CSRF_ENABLED'] = False
    from flask_login import LoginManager
    lm = LoginManager()
    lm.login_view = 'login'
    lm.init_app(app)
    lm.user_loader(lambda uid: _U() if authed else None)
    app.register_blueprint(rv.create_reports_viewer_blueprint())
    client = app.test_client()
    if authed:
        with client.session_transaction() as s:
            s['_user_id'] = '1'
            s['_fresh'] = True
    return client


@pytest.fixture
def roots(tmp_path):
    qa = tmp_path / 'qa'
    (qa / 'sub').mkdir(parents=True)
    (qa / 'sample.html').write_text('<h1>QA-SAMPLE</h1>', encoding='utf-8')
    (qa / 'sub' / 'deep.txt').write_text('DEEP-OK', encoding='utf-8')
    (qa / 'bin.exe').write_bytes(b'\x00\x01\x02')
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'secret.md').write_text('SECRET-MARKER-OUTSIDE-ROOT',
                                       encoding='utf-8')
    (qa / 'link.md').symlink_to(outside / 'secret.md')
    return {'qa': qa}


# ---------------------------------------------------------------------
# 守衛單元：_resolve_report_path 白名單內放行／一切逃脫回 None
# ---------------------------------------------------------------------
def _resolve(monkeypatch, roots, ns, fid):
    import funlab.flaskr.reports_viewer as rv
    monkeypatch.setattr(rv, 'REPORT_ROOTS', roots)
    return rv._resolve_report_path(ns, fid)


class TestGuardUnit:

    def test_in_root_allowed(self, monkeypatch, roots):
        p = _resolve(monkeypatch, roots, 'qa', 'sample.html')
        assert p is not None and p.name == 'sample.html'

    def test_nested_in_root_allowed(self, monkeypatch, roots):
        p = _resolve(monkeypatch, roots, 'qa', 'sub/deep.txt')
        assert p is not None and p.name == 'deep.txt'

    @pytest.mark.parametrize('fid', [
        '../outside/secret.md',
        'sub/../../outside/secret.md',
        '../../etc/passwd',
        '/etc/passwd',
        '..\\outside\\secret.md',
        '\x00sample.html',
    ])
    def test_traversal_and_absolute_rejected(self, monkeypatch, roots, fid):
        assert _resolve(monkeypatch, roots, 'qa', fid) is None

    def test_symlink_escape_rejected(self, monkeypatch, roots):
        # link.md 在 root 內，但 realpath 指向 root 外 → 必拒（零任意路徑讀取）
        assert _resolve(monkeypatch, roots, 'qa', 'link.md') is None

    def test_suffix_not_in_allowlist_rejected(self, monkeypatch, roots):
        assert _resolve(monkeypatch, roots, 'qa', 'bin.exe') is None

    def test_unknown_namespace_rejected(self, monkeypatch, roots):
        assert _resolve(monkeypatch, roots, 'nope', 'sample.html') is None

    def test_missing_file_rejected(self, monkeypatch, roots):
        assert _resolve(monkeypatch, roots, 'qa', 'nonexistent.html') is None


# ---------------------------------------------------------------------
# HTTP 面：白名單內 200／穿越探針必拒零外洩／匿名擋
# ---------------------------------------------------------------------
class TestViewerHttp:

    def test_whitelisted_file_served(self, monkeypatch, roots):
        c = _viewer_app(monkeypatch, roots)
        r = c.get('/reports/qa/sample.html')
        assert r.status_code == 200
        assert b'QA-SAMPLE' in r.data
        # :5111 實測缺陷釘選：mimetype 不得雙重 charset
        assert r.headers['Content-Type'] == 'text/html; charset=utf-8'

    def test_nested_file_served(self, monkeypatch, roots):
        c = _viewer_app(monkeypatch, roots)
        r = c.get('/reports/qa/sub/deep.txt')
        assert r.status_code == 200
        assert b'DEEP-OK' in r.data

    @pytest.mark.parametrize('url', [
        '/reports/qa/%2e%2e%2fsecret.md',
        '/reports/qa/%2e%2e/outside/secret.md',
        '/reports/qa/..%2F..%2Fetc%2Fpasswd',
        '/reports/qa/%2Fetc%2Fpasswd',
        '/reports/nope/sample.html',
    ])
    def test_traversal_probes_rejected_no_leak(self, monkeypatch, roots, url):
        c = _viewer_app(monkeypatch, roots)
        r = c.get(url)
        assert r.status_code != 200, url
        assert b'SECRET-MARKER-OUTSIDE-ROOT' not in r.data
        assert b'root:x:' not in r.data

    def test_listing_pages(self, monkeypatch, roots):
        c = _viewer_app(monkeypatch, roots)
        r = c.get('/reports/')
        assert r.status_code == 200 and b'qa' in r.data
        r = c.get('/reports/qa')
        assert r.status_code == 200 and b'sample.html' in r.data

    def test_anonymous_blocked(self, monkeypatch, roots):
        c = _viewer_app(monkeypatch, roots, authed=False)
        for url in ('/reports/', '/reports/qa', '/reports/qa/sample.html'):
            assert c.get(url).status_code in (302, 401, 403), url


# ---------------------------------------------------------------------
# 整 app 掛線：FunlabFlask 註冊 viewer 路由＋選單 Reports 条目
# ---------------------------------------------------------------------
VIEWER_CONFIG = """
[FunlabFlask]
TITLE = 'Viewer Test App'
APP_NAME = 'viewer-test'
APP_LOGO = '/static/logo.svg'
HOME_ENTRY = 'blank.html'
SECRET_KEY = 'pinned-test-secret-key-viewer'
PREWARM_ENABLED = false
ENV = { TESTING = true, WSGI = 'flask', PORT = 5998, DEBUG = true }

[CACHE]
CACHE_TYPE = 'SimpleCache'
"""


@pytest.fixture(scope='module')
def viewer_full_app(tmp_path_factory):
    import os
    os.environ.setdefault('QT_API', 'None')
    os.environ.setdefault('MPLBACKEND', 'Agg')
    import funlab.core.prewarm as prewarm
    prewarm.reset()
    from funlab.flaskr.app import FunlabFlask
    cfg = tmp_path_factory.mktemp('viewer_cfg') / 'config.toml'
    cfg.write_text(VIEWER_CONFIG, encoding='utf-8')
    app = FunlabFlask(configfile=str(cfg), envfile=None,
                      import_name='test_viewer_app',
                      template_folder='', static_folder=None)
    app.login_manager._request_callback = None
    yield app
    prewarm.reset()


def test_full_app_registers_viewer_routes(viewer_full_app):
    rules = {r.rule for r in viewer_full_app.url_map.iter_rules()}
    assert '/reports/' in rules
    assert '/reports/<ns>' in rules or '/reports/<str:ns>' in rules
    assert any(r.startswith('/reports/<') and 'path:' in r
               for r in rules), sorted(r for r in rules if r.startswith('/reports'))


def test_full_app_menu_has_reports_entry(viewer_full_app):
    html = viewer_full_app._mainmenu.html(layout='horizontal', user=_U())
    assert '/reports/' in html
    assert 'Reports' in html
    # :5111 實測缺陷釘選：icon 必須是既有慣例的 inline <svg>（否則渲染成壞 <img>）
    assert 'ti ti-report-analytics' not in html


def test_full_app_anonymous_reports_redirected(viewer_full_app):
    r = viewer_full_app.test_client().get('/reports/')
    assert r.status_code in (302, 401, 403)
