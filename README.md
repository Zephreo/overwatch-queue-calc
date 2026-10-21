# overwatch

Overwatch extension for the [status-updater](https://github.com/Zephreo/status-updater) Discord bot.
It runs inside the status-updater process, on the same bot account.

## Install

Clone into the host's `extensions/` folder. The folder name must be a valid
Python identifier:

```bash
git clone <this-repo-url> path/to/status-updater/extensions/overwatch
```

The host's `cog/bot.py` loads every package in `extensions/` on startup, so
nothing else needs configuring.

## Dependencies

`discord.py` comes from the host's venv. Put any extra packages in a
`requirements.txt` here; the host's `startup.bat` installs it before launch.

## Commands

- `/overwatch ping` - Check the extension is loaded
