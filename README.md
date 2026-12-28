# Telegram Upload [![Tests](https://github.com/PonomarevDA/telegram-upload/actions/workflows/tests.yml/badge.svg)](https://github.com/PonomarevDA/telegram-upload/actions/workflows/tests.yml)

Send up to 10 files to a Telegram chat or forum topic from GitHub Actions.

## Usage

Save your [BotFather](https://t.me/BotFather) token and destination chat ID as the Actions secrets
`TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. Add this step after your build on a Linux runner.

```yaml
- uses: PonomarevDA/telegram-upload@v1
  with:
    bot_token: ${{ secrets.TELEGRAM_BOT_TOKEN }}
    chat_id: ${{ secrets.TELEGRAM_CHAT_ID }}
    files: build/release/*.bin
    message: "Build ${{ github.run_number }}"
```

For multiple paths or globs, put one per line. The caption goes on the last file.

```yaml
files: |
  build/release/*.bin
  build/release/*.elf
```

## Optional inputs

- `topic_id` selects a forum topic within the destination group.
- `add_git_info: "true"` appends Git metadata and the last `commit_history` commits (default 3).
- `target` replaces `chat_id` with a JSON map such as `{"channel_id":"-1001234567890","Alice Smith":"12345"}`.
  For `build_type: dev` (default) with Git info enabled, the last commit's author name selects a chat.
  Unmatched names, missing Git info, `main`, and `tag` builds use `channel_id`. Personal chats ignore `topic_id`.
- `api_uri` sets the base URL of a [local Bot API server](https://core.telegram.org/bots/api#using-a-local-bot-api-server) for uploads over 50 MB.

[All inputs](action.yml) · [Contributing](CONTRIBUTING.md) · [Agent instructions](AGENTS.md)
