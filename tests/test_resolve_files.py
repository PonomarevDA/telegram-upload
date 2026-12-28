#!/usr/bin/env python3
import json
import sys
from email import policy
from email.parser import BytesParser
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import deploy
from deploy import BuildTypeEnum, GitInfo, resolve_files, resolve_target, resolve_topic, send_media_group


@pytest.mark.parametrize("token", ["", "  \t\n"])
def test_empty_token_fails_before_upload(token, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["deploy.py", "--bot-token", token, "--files", "missing"])
    with pytest.raises(SystemExit) as exc:
        deploy.main()

    assert exc.value.code == 2
    assert "bot_token is empty. Check the Actions secret" in capsys.readouterr().err


def test_resolve_files_relative_literal(tmp_path : Path, monkeypatch):
    test_file = tmp_path / "test.txt"
    test_file.write_text("sample content")

    monkeypatch.chdir(tmp_path)
    input_files = ["test.txt"]
    result = resolve_files(input_files)

    assert len(result) == 1
    assert result[0].resolve() == test_file.resolve()

def test_resolve_files_absolute_literal(tmp_path : Path, monkeypatch):
    test_file = tmp_path / "test.txt"
    test_file.write_text("sample content")

    input_files = [test_file]
    result = resolve_files(input_files)

    assert len(result) == 1
    assert result[0].resolve() == test_file.resolve()

def test_resolve_files_pattern(tmp_path : Path, monkeypatch):
    test_file = tmp_path / "test.txt"
    test_file.write_text("sample content")

    monkeypatch.chdir(tmp_path)
    input_files = ["*.txt"]
    result = resolve_files(input_files)

    assert len(result) == 1
    assert result[0].resolve() == test_file.resolve()

def test_resolve_files_no_files():
    with pytest.raises(FileNotFoundError):
        resolve_files(["Not a file"])


def test_multiline_files_input(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = [Path("build one.bin"), Path("release.elf")]
    for path in paths:
        path.touch()
    monkeypatch.setattr(sys, "argv", [
        "deploy.py", "--bot-token", "token", "--chat-id", "chat",
        "--files", "build one.bin\r\n  \r\n*.elf\n*.bin\n",
    ])
    sent = []
    monkeypatch.setattr(deploy, "send_media_group", lambda token, chat, files, *args: sent.extend(files))
    deploy.main()
    assert sent == paths


def test_separate_cli_patterns_still_work(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("a.bin").touch()
    Path("b.elf").touch()
    assert resolve_files(["*.bin", "*.elf"]) == [Path("a.bin"), Path("b.elf")]


def test_blank_files_input():
    with pytest.raises(FileNotFoundError):
        resolve_files([" \n\n"])


def test_resolve_target_supports_legacy_chat_id():
    assert resolve_target(None, "12345", BuildTypeEnum.DEV, None) == "12345"

def test_resolve_target_prefers_target_over_legacy_chat_id():
    target = '{"channel_id": "channel", "Alice": "alice-chat"}'
    git_info = GitInfo(
        commit_sha="abcdef12",
        commit_date="2026-04-14",
        committer_name="Alice",
        committer_email="alice@example.com",
        branch_name="feature",
        latest_tag="v1.0.0",
        commit_history=["change"],
    )

    assert resolve_target(target, "legacy-chat", BuildTypeEnum.DEV, git_info) == "alice-chat"

def test_resolve_target_uses_channel_for_stable_builds():
    target = '{"channel_id": "channel", "Alice": "alice-chat"}'
    git_info = GitInfo(
        commit_sha="abcdef12",
        commit_date="2026-04-14",
        committer_name="Alice",
        committer_email="alice@example.com",
        branch_name="main",
        latest_tag="v1.0.0",
        commit_history=["change"],
    )

    assert resolve_target(target, None, BuildTypeEnum.MAIN, git_info) == "channel"

def test_resolve_topic_none_without_topic():
    assert resolve_topic("-1001234567890", None, None) is None
    assert resolve_topic("-1001234567890", None, "") is None

def test_resolve_topic_applies_to_legacy_chat_id():
    assert resolve_topic("-1001234567890", None, "2") == "2"

def test_resolve_topic_applies_to_channel_only():
    target = '{"channel_id": "channel", "Alice": "alice-chat"}'

    assert resolve_topic("channel", target, "2") == "2"
    assert resolve_topic("alice-chat", target, "2") is None

def test_resolve_topic_rejects_non_numbers():
    with pytest.raises(ValueError):
        resolve_topic("-1001234567890", None, "general")


@pytest.mark.parametrize("count, method, topic", [
    (1, "sendDocument", None),
    (1, "sendDocument", "2"),
    (2, "sendMediaGroup", "2"),
    (10, "sendMediaGroup", None),
])
def test_upload_multipart_request(tmp_path, monkeypatch, count, method, topic):
    paths = [tmp_path / f"build {i}.bin" for i in range(count)]
    for i, path in enumerate(paths):
        path.write_bytes(bytes([i, 0, 255]))
    sent = []

    # Inspect the actual multipart body after requests has encoded the files.
    def capture(self, request, **kwargs):
        sent.append(request)
        assert kwargs["timeout"] == 42
        response = deploy.requests.Response()
        response.status_code = 200
        response._content = b'{"ok":true}'
        return response

    monkeypatch.setattr(deploy.requests.adapters.HTTPAdapter, "send", capture)
    caption = "Release 🚀\nBuild 42"
    send_media_group("token", "chat", paths, caption, 42, "https://api.example.org", topic)

    request, = sent
    assert request.method == "POST"
    assert request.url == f"https://api.example.org/bottoken/{method}"
    header = f"Content-Type: {request.headers['Content-Type']}\r\n\r\n".encode()
    body = BytesParser(policy=policy.default).parsebytes(header + request.body)
    parts = {p.get_param("name", header="content-disposition"): p for p in body.iter_parts()}
    assert parts.pop("chat_id").get_payload(decode=True) == b"chat"
    if topic:
        assert parts.pop("message_thread_id").get_payload(decode=True) == topic.encode()

    if count == 1:
        assert parts.pop("caption").get_payload(decode=True) == caption.encode()
        names = ["document"]
    else:
        names = [f"file{i}" for i in range(1, count + 1)]
        expected = [{"type": "document", "media": f"attach://{name}"} for name in names]
        expected[-1]["caption"] = caption
        assert json.loads(parts.pop("media").get_payload(decode=True)) == expected

    assert set(parts) == set(names)
    for name, path in zip(names, paths):
        assert parts[name].get_filename() == path.name
        assert parts[name].get_payload(decode=True) == path.read_bytes()


@pytest.mark.parametrize("count", [0, 11])
def test_upload_rejects_invalid_file_count(count, monkeypatch):
    monkeypatch.setattr(deploy.requests, "post", lambda *a, **kw: pytest.fail("unexpected upload"))
    with pytest.raises(SystemExit) as exc:
        send_media_group("token", "chat", [Path("missing")] * count, "caption")
    assert exc.value.code == 1


def test_send_media_group_explains_unauthorized(tmp_path, monkeypatch, caplog):
    test_file = tmp_path / "test.bin"
    test_file.touch()
    response = deploy.requests.Response()
    response.status_code = 401
    response._content = b'{"ok":false,"error_code":401,"description":"Unauthorized"}'
    monkeypatch.setattr(deploy.requests, "post", lambda *args, **kwargs: response)

    with pytest.raises(SystemExit) as exc:
        send_media_group("token", "chat", [test_file], "caption")

    assert exc.value.code == 1
    assert caplog.messages == [
        "❌ Telegram authentication failed (HTTP 401 Unauthorized).\n\n"
        "The bot token is invalid or has been revoked.\n"
        "This commonly happens after regenerating a token via @BotFather."
    ]


@pytest.mark.parametrize("error", [deploy.requests.ConnectionError, deploy.requests.Timeout])
def test_request_error_hides_token_and_closes_files(tmp_path, monkeypatch, caplog, error):
    test_file = tmp_path / "test.bin"
    test_file.touch()
    handles = []

    def fail(url, data, files, timeout):
        handles.extend(files.values())
        raise error(f"Request failed for {url}")

    monkeypatch.setattr(deploy.requests, "post", fail)
    with pytest.raises(SystemExit) as exc:
        send_media_group("123:secret", "chat", [test_file], "caption")

    assert exc.value.code == 1
    assert handles and all(handle.closed for handle in handles)
    assert error.__name__ in caplog.text
    assert "123:secret" not in caplog.text


@pytest.mark.parametrize("status, body", [
    (502, b"<html>Failed at /bot123:secret/</html>"),
    (400, b'{"ok":false,"description":"Failed at /bot123:secret/"}'),
    (200, b'{"ok":false,"description":"Request failed"}'),
])
def test_error_response_hides_token(tmp_path, monkeypatch, caplog, status, body):
    test_file = tmp_path / "test.bin"
    test_file.touch()
    response = deploy.requests.Response()
    response.status_code = status
    response._content = body
    monkeypatch.setattr(deploy.requests, "post", lambda *args, **kwargs: response)

    with pytest.raises(SystemExit):
        send_media_group("123:secret", "chat", [test_file], "caption")

    assert f"HTTP {status}" in caplog.text
    assert "123:secret" not in caplog.text
