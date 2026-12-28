#!/usr/bin/env python3
"""
Send a group of files to a Telegram chat using a bot token.
"""
import json
import os
import sys
import logging
import argparse
import subprocess
from contextlib import ExitStack
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional
import requests

logger = logging.getLogger("deploy.py")


@dataclass
class GitInfo:
    commit_sha: str
    commit_date: str
    committer_name: str
    committer_email: str
    branch_name: str
    latest_tag: str
    commit_history: list[str]

class BuildTypeEnum(str, Enum):
    DEV = "dev"
    MAIN = "main"
    TAG = "tag"

build_type_map = {
    BuildTypeEnum.TAG: "🏷 TAG BUILD",
    BuildTypeEnum.MAIN: "✅ MAIN BUILD",
    BuildTypeEnum.DEV: "🧪 DEV BUILD",
}

def resolve_target(target: Optional[str],
                   chat_id: Optional[str],
                   build_type: BuildTypeEnum,
                   git_info: Optional[GitInfo]) -> str:
    """
    Select a Telegram target. Prefer the new target JSON when provided, but keep
    --chat-id as a legacy fallback for existing users.
    """
    if not target:
        if chat_id:
            return chat_id
        raise ValueError("Either --target or --chat-id must be provided")

    target_object = json.loads(target)

    if git_info is None or build_type in [BuildTypeEnum.MAIN, BuildTypeEnum.TAG]:
        return target_object['channel_id']

    return target_object.get(git_info.committer_name, target_object['channel_id'])

def resolve_topic(chat: str, target: Optional[str], topic_id: Optional[str]) -> Optional[str]:
    """
    A forum topic belongs to one group, so it applies to --chat-id or the target's
    channel_id only, never to a developer's own chat picked from the target.
    """
    if not topic_id:
        return None

    if not topic_id.isdigit():
        raise ValueError(f"--topic-id must be a number, got '{topic_id}'")

    if target and chat != json.loads(target)['channel_id']:
        return None

    return topic_id

def get_git_info(num_commits: int) -> Optional[GitInfo]:
    """
    Return a string summarizing the current Git commit.
    """

    def run_git_command(args):
        """Helper to run a git command and return stripped string output, or None on failure."""
        return subprocess.check_output(args).decode('utf-8').strip()

    try:
        commit_sha = run_git_command(['git', 'rev-parse', '--short=8', 'HEAD'])
        commit_date = run_git_command(['git', 'log', '-1', '--format=%cd', '--date=short'])
        committer_name = run_git_command(['git', 'log', '-1', '--format=%an'])
        committer_email = run_git_command(['git', 'log', '-1', '--format=%ae'])
        branch_name = run_git_command(['git', 'rev-parse', '--abbrev-ref', 'HEAD'])

        if num_commits > 0:
            commit_history = subprocess.check_output(['git', 'log', '--pretty=format:%s',
                                            '--reverse', f'-{num_commits}']).decode('utf-8')
            commit_history = commit_history.splitlines()
        else:
            commit_history = []
        try:
            latest_tag = run_git_command(['git', 'describe', '--tags', '--abbrev=0'])
        except subprocess.CalledProcessError:
            latest_tag = "not tagged"

        return GitInfo(
            commit_sha=commit_sha,
            commit_date=commit_date,
            committer_name=committer_name,
            committer_email=committer_email,
            branch_name=branch_name,
            latest_tag=latest_tag,
            commit_history=commit_history
        )

    except subprocess.CalledProcessError as e:
        logger.error(e)
        "Could not retrieve Git commit info. Are you in a Git repo?"
        return None

    return git_info.replace('"', "'")  # Escape quotes for JSON

def resolve_files(patterns: List[str|Path]) -> List[Path]:
    """
    patterns - a list of relative or absolute paths or glob patterns. For example:
        ["build/release/application.AppImage"] - relative paths
        ["/home/user/application/build/application.apk"] - absolute paths
        ["build/release/*.bin", "build/release/*.elf"] - patterns

    Return a list of resolved files. For example:
        [Path("build/release/application.AppImage")]
        [Path("/home/user/application/build/application.apk")]
        ["build/release/node.bin", "build/release/node.bin"]

    Raise exceptions on failure:
        FileNotFoundError if no files have been found
    """
    # Docker actions pass a YAML block scalar as one argument. Spaces belong to filenames.
    patterns = [
        line.strip()
        for pattern in patterns
        for line in str(pattern).splitlines()
        if line.strip()
    ]
    all_matched = []

    logger.debug(f"Resolving patterns: {' '.join(map(str, patterns))}")

    for pattern in patterns:
        if os.path.isabs(pattern):
            all_matched.append(Path(pattern))
            continue

        matched = list(Path().glob(pattern))
        if not matched:
            # If the glob found nothing, check if 'pattern' is a literal file path
            possible_path = Path(pattern)
            if possible_path.exists():
                matched = [possible_path]

        all_matched.extend(matched)

    # Remove duplicates, sort
    unique_files = sorted(set(all_matched))
    if not unique_files:
        raise FileNotFoundError(f"No files found for patterns: {patterns}")

    logger.debug(f"Resolved files: {', '.join(map(str, unique_files))}")

    return unique_files

def send_media_group(telegram_bot_token: str,
                     telegram_chat_id: str,
                     files: List[Path],
                     caption: str,
                     read_timeout: float = 30,
                     telegram_uri: str = "https://api.telegram.org",
                     topic_id: Optional[str] = None) -> None:
    """
    Send a single message to a given Telegram Chat with a given API token
    containing multiple files with a capture to the last one.
    With topic_id, the message goes to that topic of a group with topics.
    """
    assert isinstance(telegram_bot_token, str)
    assert isinstance(telegram_chat_id, str)
    assert isinstance(files, list)
    assert isinstance(caption, str)

    if len(files) == 0:
        logger.error("Nothing to send")
        sys.exit(1)

    if len(files) > 10:
        logger.error("Too many files to send")
        sys.exit(1)

    media_json_array: List[Dict[str, str] | None] = [None] * len(files)

    for idx in range(0, len(files) - 1):
        media_json_array[idx] = {"type": "document", "media": f"attach://file{idx + 1}"}

    media_json_array[len(files) - 1] = {
        "type": "document",
        "media": f"attach://file{len(files)}",
        "caption": caption
    }

    media_payload = {
        'chat_id': telegram_chat_id,
        'media': json.dumps(media_json_array)
    }
    if topic_id:
        media_payload['message_thread_id'] = topic_id
    logger.debug(f"Sending media payload: {json.dumps(media_payload)}")

    with ExitStack() as stack:
        files_payload = {
            f"file{idx}": stack.enter_context(open(path, "rb"))
            for idx, path in enumerate(files, start=1)
        }
        url = f"{telegram_uri}/bot{telegram_bot_token}/sendMediaGroup"
        try:
            response = requests.post(url, data=media_payload, files=files_payload, timeout=read_timeout)
        except requests.RequestException as exc:
            # The exception text can include the full URL with the bot token.
            logger.error(
                "Telegram request failed (%s). Check the network connection and api_uri.",
                type(exc).__name__,
            )
            sys.exit(1)

    if response.status_code == 401:
        logger.error(
            "❌ Telegram authentication failed (HTTP 401 Unauthorized).\n\n"
            "The bot token is invalid or has been revoked.\n"
            "This commonly happens after regenerating a token via @BotFather."
        )
        sys.exit(1)

    try:
        result = response.json()
    except ValueError:
        logger.error("Telegram API returned invalid JSON (HTTP %d).", response.status_code)
        sys.exit(1)

    if not isinstance(result, dict):
        logger.error("Unexpected Telegram API response (HTTP %d).", response.status_code)
        sys.exit(1)

    if response.status_code != 200 or result.get("ok") is not True:
        description = str(result.get("description", "Unknown error")).replace(telegram_bot_token, "***")
        logger.error("Telegram API call failed (HTTP %d). %s", response.status_code, description)
        sys.exit(1)

    logger.info("Files have been send.")

def main():
    logging.basicConfig(level=logging.INFO)

    def str2bool(v):
        if isinstance(v, bool):
            return v
        if v.lower() in ('yes', 'true', 't', 'y', '1'):
            return True
        elif v.lower() in ('no', 'false', 'f', 'n', '0'):
            return False
        else:
            raise argparse.ArgumentTypeError('Boolean value expected.')

    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument('--bot-token', required=True,
                        help='Telegram bot token')

    parser.add_argument('--chat-id', required=False,
                        help='Telegram chat ID')

    parser.add_argument('--target', required=False,
                        help='Target JSON to send to')

    parser.add_argument('--topic-id', required=False,
                        help='Topic (message thread) ID in the group of --chat-id or channel_id')

    parser.add_argument('--build-type', default=BuildTypeEnum.DEV,
                        help='Which build type is this (dev, tag, main)',
                        choices=[x.value for x in BuildTypeEnum],
                        type=BuildTypeEnum)

    parser.add_argument('--files', nargs='+', required=True,
                        help='File paths or glob patterns (e.g. "build/*.bin" "firmware.elf")')

    parser.add_argument('--message', default=" ",
                        help="An optional message appended to the last file")

    parser.add_argument('--add-git-info', type=str2bool, default=False,
                        help='If true, append info about the latest git commit.')

    parser.add_argument('--timeout', default=float(30),
                        help='Read request timeout. By default 30 seconds.')
    parser.add_argument('--api_uri', default="https://api.telegram.org",
                        help='If set, uses this URI for the Telegram API.')
    parser.add_argument('--commit_history', default=3, type=int,
                        help='Number of commits to include in the commit history')

    parser.add_argument('--verbose', type=str2bool, required=False, default=False)


    args = parser.parse_args()

    if not args.bot_token.strip():
        parser.error("bot_token is empty. Check the Actions secret passed to bot_token.")

    logger.setLevel(logging.INFO if not args.verbose else logging.DEBUG)

    logger.debug(f'In directory: {os.getcwd()}')
    logger.debug(f'Content: {os.listdir(os.getcwd())}')

    # Resolve the user-provided file inputs
    try:
        resolved_files = resolve_files(args.files)
    except (ValueError, FileNotFoundError) as e:
        logger.error(str(e))
        sys.exit(1)

    # Build final message
    message = f"{args.message}\n"
    info = None
    if args.add_git_info:
        info = get_git_info(args.commit_history)
        if info is None:
            message += "Could not retrieve Git commit info. Are you in a Git repo?\n"
        else:
            build_type = build_type_map[args.build_type]
            message += (f"{build_type} • {info.branch_name}\n"
                        f"Commit: {info.commit_sha} • {info.commit_date} • {info.committer_name}\n"
                        f"Base tag: {info.latest_tag}\n\n"
                        f"Recent changes:\n"
                        f"{chr(10).join(['- '+x for x in info.commit_history])}")
    logger.debug(f"Final message: {message}")

    try:
        target = resolve_target(args.target, args.chat_id, args.build_type, info)
        topic = resolve_topic(target, args.target, args.topic_id)
    except (json.JSONDecodeError, KeyError, ValueError) as e:
        logger.error(str(e))
        sys.exit(1)

    send_media_group(args.bot_token, target, resolved_files, message, float(args.timeout), args.api_uri, topic)

if __name__ == '__main__':
    main()
