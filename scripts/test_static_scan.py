"""Static content scans: no fake data, no DatingApp refs, no bad patterns."""
import os, re, pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")

class TestStaticScan:
    def test_no_href_hash_in_templates(self):
        bad = []
        for dirpath, _, files in os.walk(os.path.join(ROOT, "templates")):
            for f in files:
                if f.endswith(".html"):
                    path = os.path.join(dirpath, f)
                    for i, line in enumerate(open(path), 1):
                        if re.search(r'href\s*=\s*["\']#["\']', line):
                            bad.append(f"{os.path.relpath(path, ROOT)}:{i}")
        assert not bad, f"href=\"#\" found: {bad}"

    def test_no_javascript_void(self):
        bad = []
        for dirpath, _, files in os.walk(os.path.join(ROOT, "static")):
            for f in files:
                if f.endswith((".js", ".html")):
                    path = os.path.join(dirpath, f)
                    for i, line in enumerate(open(path), 1):
                        if "javascript:void" in line:
                            bad.append(f"{os.path.relpath(path, ROOT)}:{i}")
        for dirpath, _, files in os.walk(os.path.join(ROOT, "templates")):
            for f in files:
                if f.endswith(".html"):
                    path = os.path.join(dirpath, f)
                    for i, line in enumerate(open(path), 1):
                        if "javascript:void" in line:
                            bad.append(f"{os.path.relpath(path, ROOT)}:{i}")
        assert not bad, f"javascript:void found: {bad}"

    def test_no_datingapp_in_templates(self):
        bad = []
        for dirpath, _, files in os.walk(os.path.join(ROOT, "templates")):
            for f in files:
                if f.endswith(".html"):
                    path = os.path.join(dirpath, f)
                    content = open(path).read()
                    for pat in ["DatingApp", "dating-app", "dating_app"]:
                        if pat in content:
                            bad.append(f"{os.path.relpath(path, ROOT)}: {pat}")
        assert not bad, f"Branding: {bad}"

    def test_no_datingapp_in_css_js(self):
        bad = []
        for ext in (".css", ".js"):
            for dirpath, _, files in os.walk(os.path.join(ROOT, "static")):
                for f in files:
                    if f.endswith(ext):
                        path = os.path.join(dirpath, f)
                        content = open(path).read()
                        for pat in ["DatingApp", "dating-app"]:
                            if pat in content:
                                bad.append(f"{os.path.relpath(path, ROOT)}: {pat}")
        assert not bad, f"Branding: {bad}"

    def test_no_hardcoded_member_names_in_py(self):
        bad = []
        path = os.path.join(ROOT, "app.py")
        content = open(path).read()
        for pat in ["hardcoded", "fallback_profiles", "mock_user", "fake_user", "demo_user"]:
            if pat in content.lower():
                bad.append(pat)
        assert not bad, f"Fake patterns: {bad}"

    def test_no_mock_or_sample_in_templates(self):
        bad = []
        for dirpath, _, files in os.walk(os.path.join(ROOT, "templates")):
            for f in files:
                if f.endswith(".html"):
                    path = os.path.join(dirpath, f)
                    content = open(path).read().lower()
                    for pat in ["mock user", "sample user", "fake profile", "demo account"]:
                        if pat in content:
                            bad.append(f"{os.path.relpath(path, ROOT)}: {pat}")
        assert not bad, f"Fake content: {bad}"

    def test_no_wrong_csrf_field_name(self):
        bad = []
        for dirpath, _, files in os.walk(os.path.join(ROOT, "templates")):
            for f in files:
                if f.endswith(".html"):
                    path = os.path.join(dirpath, f)
                    for i, line in enumerate(open(path), 1):
                        if 'name="csrf_token"' in line:
                            bad.append(f"{os.path.relpath(path, ROOT)}:{i}")
        assert not bad, f"POST forms must use name='_csrf_token', found: {bad}"
