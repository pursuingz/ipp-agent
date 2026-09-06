import pytest

from telecom_agent import i18n, scheduler
from telecom_agent.parsing import router


@pytest.mark.parametrize("language,missing,empty,unsupported", [
    ("en", "File not found", "file_paths must not be empty", "Unsupported platform"),
    ("fr", "Fichier introuvable", "file_paths ne doit pas être vide", "Plateforme non prise en charge"),
    ("zh", "文件不存在", "file_paths 不能为空", "不支持的平台"),
])
def test_runtime_validation_localized_without_changing_identifiers(
    language, missing, empty, unsupported, tmp_path, monkeypatch,
):
    monkeypatch.setattr(i18n, "_current", language)
    path = str(tmp_path / "Original course.txt")
    result = router.parse_file(path)
    assert result["ok"] is False
    assert missing in result["error"] and path in result["error"]
    assert router.parse_files([])["error"] == empty
    monkeypatch.setattr(scheduler.sys, "platform", "unsupported-test-platform")
    with pytest.raises(RuntimeError, match=unsupported):
        scheduler.install_daemons()
    assert "unsupported-test-platform" in scheduler.daemon_status()["error"]


@pytest.mark.parametrize("language", ["en", "fr", "zh"])
@pytest.mark.parametrize("backend", ["pdf_ocr", "paddleocr", "whisper"])
def test_missing_backend_is_structured_and_independent_of_ui_language(
    language, backend, tmp_path, monkeypatch,
):
    from telecom_agent.agent.tools import _detect_missing_parse_backend

    source = tmp_path / "original.bin"
    source.write_bytes(b"synthetic")
    monkeypatch.setattr(router, "_has_module", lambda _: False)
    monkeypatch.setattr(i18n, "_current", language)
    result = router.parse_file(str(source), strategy=backend)
    assert result["missing_backend"] == backend
    monkeypatch.setattr(i18n, "_current", "en" if language != "en" else "fr")
    assert _detect_missing_parse_backend(result) == backend
