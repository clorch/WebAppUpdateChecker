# WebAppUpdateChecker

Checks the versions of installed web applications against the latest
release tags of their upstream git repositories and reports which
installations are outdated.

The current version of an installation is read from a file (e.g. a
`version.php`) or from the output of a command, using per-app regular
expressions. The latest version is determined from the tags of the
upstream git repository (via `git ls-remote`, with caching — no full
clone of the upstream repos is required).

## Requirements

* Python 3
* git

```bash
pip install -r requirements.txt
```

## Usage

```bash
python3 wauc/wauc.py [command]
```

| Command | Description |
|---------|-------------|
| `short` *(default)* | One line per installation with a colored version status |
| `full` | Detailed output per installation (app, path, versions) |
| `json` | Machine-readable report (see below) |
| `test-prepare` | Clone all app repositories (shallow) into `test/` and write `config/installations-test.yml` |
| `test-run` | Check the versions of the test installations |

Options:

* `--cache-age SECONDS` — maximum age of the cached tag lists
  (default: 3600). Use `--cache-age 0` to force a refresh.
* `--no-commands` — never execute `current-command` binaries. The
  command is resolved relative to the installation path, so as root it
  is a code execution path through a customer-writable directory; use
  this option for unattended/production runs.

Both options may be given before or after the command.

Exit codes: `0` = everything checked, `1` = at least one installation
is outdated (`json` only, handy for cron), `2` = configuration error
(unreadable/broken YAML, unknown app, no installations).

The commands `test_prepare` and `test_run` are still accepted as
aliases for backwards compatibility.

Example output (`short`):

```
dc-mediawiki     1.46.2 < 1.46.3
dc-modx          3.2.4
nextcloud        35.0.3
wsch-wordpress   6.7.12 < 7.1.5
```

Green = up to date, red = update available, yellow = newer than the
latest tag (e.g. a pre-release installed manually).

## JSON output

`json` prints a single JSON document instead of the text report:

```json
{
  "generated": 1796406868,
  "counts": { "total": 14, "outdated": 5, "errors": 0 },
  "installations": [
    {
      "name": "wschm-wordpress",
      "app": "wordpress",
      "path": "/var/www/wschm/docs/der-weinschmecker.com/www",
      "current": "6.7.12",
      "latest": "7.1.5",
      "status": "outdated",
      "error": null
    }
  ]
}
```

`status` is one of `ok`, `outdated`, `newer` (installed version is
newer than the newest release tag, e.g. a manually installed
pre-release) or `error` (with a human-readable `error` string). The
text report (`short`/`full`) is derived from the same data, so both
cannot drift apart.

## Configuration

Two configuration files live in `config/`:

### `installations.yml` — your installations

One entry per installation, referencing an app definition by name:

```yaml
nextcloud:
  app: nextcloud
  path: /var/www/example.com/cloud
```

This file contains your server paths and is therefore git-ignored.

### `apps.yml` — app definitions

Describes how to determine the current and the latest version of an
app:

```yaml
grav:
  url: https://github.com/getgrav/grav.git
  tag-regex: '([0-9]+)\.([0-9]+)\.([0-9]+)'      # captures of the newest tag
  tag-exclude: '.*(?:rc|alpha|beta).*'           # tags to ignore
  current-file: system/defines.php              # relative to the install path
  current-file-regex: 'define\("GRAV_VERSION",\s*"([0-9]*)\.?([0-9]*)?\.?([0-9]*)?"\);'
```

Instead of reading a file, the current version can be determined by
running a command (binary is resolved relative to the installation
path):

```yaml
gitea:
  url: https://github.com/go-gitea/gitea.git
  tag-regex: 'v([0-9]+)\.?([0-9]+)?\.?([0-9]+)?'
  tag-exclude: '.*(?:rc|alpha|beta|-b|dev).*'
  current-command: 'gitea --version'
  current-command-regex: 'Gitea version \s*([0-9]*)\.?([0-9]*)?\.?([0-9]*)?'
```

Notes:

* The captured groups of `tag-regex` form the latest version, the
  groups of `current-file-regex` (or `current-command-regex`) the
  installed version. `current-*-regex` may also be a list of
  expressions, e.g. when major/minor/revision are defined in
  separate places.
* Both versions are compared segment by segment (numerically for
  digits, lexically otherwise); missing segments count as `0`.

To add a new app, copy an existing definition, adjust the repository
URL and the regular expressions (the test repositories cloned by
`test-prepare` are handy to develop the `current-file-regex` against),
and add it to `apps.yml`.

## Testing

`test-prepare` clones all configured app repositories into `test/`
(shallow) and writes `config/installations-test.yml`. `test-run` then
checks the versions of these test clones — useful to verify that the
regular expressions still match after an app changed its version
file.

## Caching

Tag lists fetched via `git ls-remote` are cached in `cache/` as JSON,
keyed by the repository URL. Entries older than the cache age (see
`--cache-age`) are purged on every run.

## License

[MIT](LICENSE) © Clemens Horch
