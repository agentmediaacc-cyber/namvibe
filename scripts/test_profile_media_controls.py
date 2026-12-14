"""Browser regressions for media controls using a disposable local profile.

Storage writes are intercepted in the multipart contract test. Camera tests use
Chromium's synthetic device; no physical camera or production account is used.
"""
import io
import os

import pytest
from PIL import Image
from playwright.sync_api import expect
from conftest import _get_profile_cookies, _ensure_test_user

BASE = os.environ.get("BASE_URL", "http://127.0.0.1:55441")


@pytest.fixture
def media_page(pw):
    from app import app, _execute
    uid = _ensure_test_user("audit_media")
    with app.app_context():
        _execute("UPDATE users SET account_status='verified', first_name='Media', last_name='Audit' WHERE id=%s", (uid,))
        _execute(
            "INSERT INTO profile_core (user_id, display_name, full_name, profile_status) "
            "VALUES (%s, 'Media audit', 'Media audit', 'active') "
            "ON CONFLICT (user_id) DO UPDATE SET profile_status='active'", (uid,))
    cookies = _get_profile_cookies("audit_media")
    browser = pw.chromium.launch(args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"])
    context = browser.new_context(viewport={"width":390, "height":844}, permissions=["camera"])
    context.add_cookies([{"name": k, "value": v, "domain":"127.0.0.1", "path":"/"} for k,v in cookies.items()])
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    response = page.goto(BASE + "/profile/media", wait_until="networkidle")
    assert response.status == 200
    yield page
    assert not errors
    context.close()
    browser.close()


@pytest.fixture
def png_upload():
    image = Image.new("RGB", (720, 480), (34, 120, 165))
    data = io.BytesIO()
    image.save(data, format="PNG")
    return {"name":"audit-photo.png", "mimeType":"image/png", "buffer":data.getvalue()}


def test_media_tabs_keyboard_and_header_upload_follow_selection(media_page):
    page = media_page
    gallery = page.get_by_role("tab", name="Gallery", exact=True)
    gallery.click()
    expect(gallery).to_have_attribute("aria-selected", "true")
    expect(page.locator('[data-panel="gallery"]')).to_be_visible()
    expect(page.locator('[data-panel="profile"]')).to_be_hidden()
    with page.expect_file_chooser() as picker:
        page.locator("#openUploadBtn").click()
    assert picker.value.element.get_attribute("id") == "fileInputGallery"
    picker.value.set_files([])
    gallery.focus()
    page.keyboard.press("ArrowLeft")
    expect(page.get_by_role("tab", name="Intros", exact=True)).to_be_focused()
    expect(page.locator('[data-panel="intro"]')).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def test_gallery_selection_preview_remove_and_explicit_audience_submit(media_page, png_upload):
    page = media_page
    page.get_by_role("tab", name="Gallery", exact=True).click()
    requests = []
    def capture(route):
        requests.append(route.request)
        route.fulfill(status=200, content_type="text/html", body="<h1>Test upload request received</h1>")
    page.route("**/profile/media/upload", capture)
    page.locator("#fileInputGallery").set_input_files(png_upload)
    expect(page.locator('[data-panel="gallery"] .media-selected-preview img')).to_be_visible()
    expect(page.locator('[data-panel="gallery"] .media-file-selection')).to_contain_text("ready to upload")
    assert requests == []
    select = page.locator("#visibilityGallery")
    assert select.locator("option").evaluate_all("(items)=>items.map(item=>item.value)") == ["public", "members", "friends", "matches", "nobody"]
    select.select_option("friends")
    page.locator('[data-panel="gallery"]').get_by_role("button", name="Remove selection").click()
    assert page.locator("#fileInputGallery").evaluate("(el)=>el.files.length") == 0
    expect(page.get_by_role("button", name="Upload to gallery", exact=True)).to_be_disabled()
    page.locator("#fileInputGallery").set_input_files(png_upload)
    page.get_by_role("button", name="Upload to gallery", exact=True).click()
    expect(page.get_by_role("heading", name="Test upload request received")).to_be_visible()
    assert len(requests) == 1
    payload = requests[0].post_data_buffer
    audience_sent = b'name="visibility"\r\n\r\nfriends' in payload
    type_sent = b'name="media_type"\r\n\r\nphoto' in payload
    file_sent = b'filename="audit-photo.png"' in payload
    assert audience_sent and type_sent and file_sent


def test_profile_crop_use_cancel_and_focus_are_manual(media_page, png_upload):
    page = media_page
    uploads = []
    page.on("request", lambda req: uploads.append(req.url) if req.url.endswith("/profile/media/upload") else None)
    page.locator("#fileInputProfile").set_input_files(png_upload)
    modal = page.locator(".media-editor-modal")
    expect(modal).to_be_visible()
    page.locator(".media-editor__zoom").fill("1.5")
    page.locator("[data-editor-rotate]").click()
    page.locator("[data-editor-save]").click()
    expect(modal).to_have_count(0)
    expect(page.locator('[data-panel="profile"] .media-selected-preview img')).to_be_visible()
    size = page.locator('[data-panel="profile"] .media-selected-preview img').evaluate("(el)=>({w:el.naturalWidth,h:el.naturalHeight})")
    assert size == {"w":800, "h":800}
    assert uploads == []
    page.locator("#fileInputProfile").set_input_files(png_upload)
    expect(modal).to_be_visible()
    page.locator(".media-editor__zoom").focus()
    page.keyboard.press("Shift+Tab")
    expect(page.locator("[data-editor-save]")).to_be_focused()
    page.keyboard.press("Escape")
    expect(modal).to_have_count(0)
    assert page.locator("#fileInputProfile").evaluate("(el)=>el.files.length") == 0
    expect(page.get_by_role("button", name="Upload profile photo", exact=True)).to_be_disabled()
    assert page.evaluate("document.body.style.overflow") != "hidden"


def test_invalid_selection_cannot_leave_ready_file(media_page, png_upload):
    page = media_page
    page.get_by_role("tab", name="Gallery", exact=True).click()
    page.locator("#fileInputGallery").set_input_files(png_upload)
    page.locator("#fileInputGallery").set_input_files({"name":"script.svg","mimeType":"image/svg+xml","buffer":b"<svg/>"})
    expect(page.locator('[data-panel="gallery"] .media-file-selection')).to_contain_text("supported")
    expect(page.locator('[data-panel="gallery"] .media-selected-preview')).to_have_count(0)
    expect(page.get_by_role("button", name="Upload to gallery", exact=True)).to_be_disabled()
    assert page.locator("#fileInputGallery").evaluate("(el)=>el.files.length") == 0


def test_native_video_picker_cancel_restores_normal_upload(media_page):
    page = media_page
    page.get_by_role("tab", name="Gallery", exact=True).click()
    with page.expect_file_chooser() as picker:
        page.locator('[data-panel="gallery"]').get_by_role("button", name="Record video", exact=True).click()
    input_el = picker.value.element
    assert input_el.get_attribute("accept") == "video/*"
    assert input_el.get_attribute("capture") == "environment"
    picker.value.set_files([])
    page.locator("#fileInputGallery").dispatch_event("cancel")
    assert page.locator("#fileInputGallery").get_attribute("capture") is None
    assert "image/jpeg" in page.locator("#fileInputGallery").get_attribute("accept")
    with page.expect_file_chooser() as normal:
        page.locator("#openUploadBtn").click()
    assert "image/jpeg" in normal.value.element.get_attribute("accept")
    assert normal.value.element.get_attribute("capture") is None
    normal.value.set_files([])


def test_synthetic_camera_capture_is_previewed_before_upload(media_page):
    page = media_page
    page.locator("#cameraBtnProfile").click()
    expect(page.locator("#cameraModal")).to_have_attribute("aria-hidden", "false")
    expect(page.locator("#cameraCaptureBtn")).to_be_enabled(timeout=10000)
    page.evaluate("window.auditStream = document.querySelector('#cameraVideo').srcObject")
    page.locator("#cameraCaptureBtn").click()
    expect(page.locator(".media-editor-modal")).to_be_visible()
    assert page.evaluate("window.auditStream.getTracks().every(track=>track.readyState === 'ended')")
    expect(page.locator("#cameraModal")).to_have_attribute("aria-hidden", "true")
    page.locator("[data-editor-save]").click()
    expect(page.locator('[data-panel="profile"] .media-selected-preview img')).to_be_visible()
    expect(page.get_by_role("button", name="Upload profile photo", exact=True)).to_be_enabled()


def test_camera_cancel_during_permission_request_stops_late_stream(media_page):
    page = media_page
    page.evaluate("""() => {
        const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
        navigator.mediaDevices.getUserMedia = constraints => original(constraints).then(stream => {
            window.auditLateStream = stream;
            return new Promise(resolve => setTimeout(() => resolve(stream), 250));
        });
    }""")
    page.locator("#cameraBtnProfile").click()
    page.locator("#cameraCloseBtn").click()
    page.wait_for_function("window.auditLateStream && window.auditLateStream.getTracks().every(track => track.readyState === 'ended')")
    expect(page.locator("#cameraModal")).to_have_attribute("aria-hidden", "true")


def test_media_setup_return_is_whitelisted(media_page):
    page = media_page
    page.goto(BASE + "/profile/media?next=/profile/onboarding")
    expect(page.get_by_role("link", name="Back to setup", exact=True)).to_have_attribute("href", "/profile/onboarding")
    assert page.locator('.media-upload-form input[name="next"]').count() == 5
    page.goto(BASE + "/profile/media?next=https://example.invalid")
    expect(page.get_by_role("link", name="Back to profile", exact=True)).to_have_attribute("href", "/profile")
    assert page.locator('.media-upload-form input[name="next"]').count() == 0


def test_voice_and_recorded_video_have_playable_manual_previews(media_page):
    import wave
    page = media_page
    page.get_by_role("tab", name="Intros", exact=True).click()
    data = io.BytesIO()
    with wave.open(data, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b"\x00\x00" * 800)
    page.locator("#fileInputVoice").set_input_files({"name":"audit-voice.wav", "mimeType":"audio/wav", "buffer":data.getvalue()})
    expect(page.locator('#fileInputVoice').locator('xpath=ancestor::form').locator(".media-selected-preview audio")).to_be_visible()
    expect(page.get_by_role("button", name="Upload voice", exact=True)).to_be_enabled()
    page.evaluate("""async () => {
        const canvas = document.createElement('canvas');
        canvas.width = 160; canvas.height = 120;
        const context = canvas.getContext('2d');
        context.fillStyle = '#2278a5'; context.fillRect(0,0,160,120);
        const stream = canvas.captureStream(10);
        const recorder = new MediaRecorder(stream, {mimeType: 'video/webm'});
        const chunks = [];
        recorder.ondataavailable = event => chunks.push(event.data);
        const blob = await new Promise(resolve => {
            recorder.onstop = () => resolve(new Blob(chunks, {type:'video/webm'}));
            recorder.start();
            setTimeout(() => recorder.stop(), 250);
        });
        stream.getTracks().forEach(track => track.stop());
        const transfer = new DataTransfer();
        transfer.items.add(new File([blob], 'audit-video.webm', {type:'video/webm'}));
        const input = document.querySelector('#fileInputVideoIntro');
        input.files = transfer.files;
        input.dispatchEvent(new Event('change', {bubbles:true}));
    }""")
    expect(page.locator('#fileInputVideoIntro').locator('xpath=ancestor::form').locator(".media-selected-preview video")).to_be_visible()
    page.wait_for_function("document.querySelector('#fileInputVideoIntro').closest('form').querySelector('video').readyState >= 1")
    expect(page.get_by_role("button", name="Upload video", exact=True)).to_be_enabled()
    page.locator("#visibilityVideoIntro").select_option("nobody")
    assert page.locator("#visibilityVoice").input_value() == "public"
