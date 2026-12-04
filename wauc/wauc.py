#!/usr/bin/env python3
import os
import sys
import time
import json
import re
import hashlib
import shlex
import subprocess
import argparse
import yaml
import git
from termcolor import colored


class WaucError(Exception):
    """Configuration problem (missing file, broken YAML, no mapping)."""


class WebAppUpdateChecker():
    def __init__(self, rootdir, cache_age=3600, allow_commands=True):
        self._apps = []
        self._testdir = os.path.join(rootdir, "test")
        self._configdir = os.path.join(rootdir, "config")
        self._cachedir = os.path.join(rootdir, "cache")
        self._cache_age = cache_age
        # current-command runs a binary from inside the installation
        # directory.  Harmless for local testing, but as root it is a
        # code-execution path through a customer-writable directory,
        # so --no-commands disables it for the production inventory.
        self._allow_commands = allow_commands

    def run(self, command="short"):
        """Execute a command.  Returns the process exit code: 0 = all
        fine, 1 = at least one installation is outdated (json only),
        2 = configuration error."""
        try:
            with open(os.path.join(self._configdir, "apps.yml"), 'r') as ymlfile:
                self._apps = yaml.safe_load(ymlfile) or {}
        except (OSError, yaml.YAMLError) as err:
            print(self._color("cannot load apps.yml: {:}".format(err), "red"),
                  file=sys.stderr)
            return 2

        self._clean_cache()

        installations = os.path.join(self._configdir, "installations.yml")
        installations_test = os.path.join(self._configdir, "installations-test.yml")

        if command == "short":
            return 0 if self.check_versions(installations, verbose=False) else 2
        if command == "full":
            return 0 if self.check_versions(installations, verbose=True) else 2
        if command == "json":
            try:
                report = self.json_report(installations)
            except WaucError as err:
                print(self._color(str(err), "red"), file=sys.stderr)
                return 2
            print(json.dumps(report, indent=2, sort_keys=True))
            return 1 if report["counts"]["outdated"] > 0 else 0
        if command == "test-prepare":
            self.test_prepare()
            return 0
        if command == "test-run":
            return 0 if self.check_versions(installations_test, verbose=True) else 2
        raise ValueError("unknown command: {:}".format(command))

    def test_prepare(self):
        installations = {}

        if not os.path.exists(self._testdir):
            os.makedirs(self._testdir)

        for app in self._apps:
            print(app)

            repo_path = os.path.join(self._testdir, app + ".git")
            installations[app + "-test"] = {"app": app, "path": repo_path}

            if not os.path.exists(repo_path):
                print("   Cloning repository...")
                git.Repo.clone_from(self._apps[app]["url"], repo_path, depth=1)

        f = os.path.join(self._configdir, "installations-test.yml")
        with open(f, 'w') as outfile:
            yaml.dump(installations, outfile, default_flow_style=False)

    def _load_installations(self, configfile):
        """Read and validate installations.yml, raising WaucError."""
        try:
            with open(configfile, 'r') as ymlfile:
                installations = yaml.safe_load(ymlfile) or {}
        except OSError as err:
            raise WaucError("cannot read {:}: {:}".format(configfile, err))
        except yaml.YAMLError as err:
            raise WaucError("invalid YAML in {:}: {:}".format(configfile, err))

        if not isinstance(installations, dict):
            raise WaucError("invalid content in {:}: mapping expected"
                            .format(configfile))

        if not installations:
            raise WaucError("no installations found in {:}".format(configfile))

        return installations

    def collect_versions(self, configfile):
        """Check every installation and return the results as a list of
        dicts (name, app, path, current, latest, status, error).

        status is one of: ok, outdated, newer, error.  Text output and
        JSON output are both derived from this, so they cannot drift.
        """
        installations = self._load_installations(configfile)
        rows = []

        for inst in sorted(installations):
            entry = installations[inst] if isinstance(installations[inst], dict) else {}
            app = entry.get('app')
            path = entry.get('path')

            row = {
                'name': inst,
                'app': app,
                'path': path,
                'current': None,
                'latest': None,
                'status': 'error',
                'error': None,
            }

            if app not in self._apps:
                row['error'] = 'unknown app definition'
                rows.append(row)
                continue

            current = self.get_current_version(app, path)
            latest = self.get_latest_version(app)

            if current:
                row['current'] = self._format_version(current)
            if latest:
                row['latest'] = self._format_version(latest)

            if not current:
                row['error'] = 'could not get current version'
            elif not latest:
                row['error'] = 'could not determine latest version'
            else:
                compare = self._compare_versions(current, latest)
                if compare < 0:
                    row['status'] = 'outdated'
                elif compare > 0:
                    row['status'] = 'newer'
                else:
                    row['status'] = 'ok'

            rows.append(row)

        return rows

    def json_report(self, configfile):
        """Machine-readable report for the clho-it admin app."""
        rows = self.collect_versions(configfile)

        return {
            'generated': int(time.time()),
            'counts': {
                'total': len(rows),
                'outdated': sum(1 for r in rows if r['status'] == 'outdated'),
                'errors': sum(1 for r in rows if r['status'] == 'error'),
            },
            'installations': rows,
        }

    def check_versions(self, configfile, verbose=True):
        """Print a human-readable report.  Returns False on config errors."""
        try:
            rows = self.collect_versions(configfile)
        except WaucError as err:
            print(self._color(str(err), "red"))
            return False

        max_app_len = max(len(r['name']) for r in rows)

        for row in rows:
            if verbose:
                print("=== " + row['name'] + " ===")
                print(" App:     " + str(row['app']))
                print(" Path:    " + str(row['path']))
                print(" Version: ", end="")
            else:
                print(row['name'].ljust(max_app_len + 2), end="")

            if row['status'] == 'error':
                print(self._color(row['error'], "red"))
            elif row['status'] == 'outdated':
                print("{:} < {:}".format(
                    self._color(row['current'], "red"), row['latest']))
            elif row['status'] == 'newer':
                print("{:} > {:}".format(
                    self._color(row['current'], "yellow"), row['latest']))
            else:
                print(self._color(row['current'], "green"))

            if verbose:
                print("")

        return True

    def _color(self, text, color):
        if sys.stdout.isatty():
            return colored(text, color)
        return text

    def _clean_cache(self):
        for fn in os.listdir(self._cachedir):
            f = os.path.join(self._cachedir, fn)
            if not os.path.isfile(f):
                continue
            if os.path.getmtime(f) < time.time() - self._cache_age:
                os.remove(f)

    def _format_version(self, version):
        s = ""
        for n in version:
            if len(s) > 0:
                if n.isdigit():
                    s += "."
                else:
                    s += "-"
            s += n

        return s

    def _compare_versions(self, v1a, v2a):
        v1 = v1a[:]
        v2 = v2a[:]

        # Pad the shorter version so segment counts match ("1.2" == "1.2.0").
        diff = len(v1) - len(v2)
        if diff < 0:
            v1.extend(["0"] * -diff)
        elif diff > 0:
            v2.extend(["0"] * diff)

        for a, b in zip(v1, v2):
            if a.isdigit() and b.isdigit():
                if int(a) > int(b):
                    return 1
                if int(a) < int(b):
                    return -1
            else:
                # Non-numeric segments (e.g. "pl", "dev"): compare
                # lexically instead of silently declaring them equal.
                if a > b:
                    return 1
                if a < b:
                    return -1
        return 0

    def get_current_version(self, app, path):
        current_version = []
        contents = ""
        pattern = ""

        if 'current-file' in self._apps[app]:
            pattern = self._apps[app]['current-file-regex']
            file = os.path.join(path, self._apps[app]['current-file'])

            if os.path.isfile(file):
                with open(file, "r", encoding='utf8') as f:
                    contents = f.read()

        if contents == '' and self._allow_commands and 'current-command' in self._apps[app]:
            pattern = self._apps[app]['current-command-regex']
            argv = shlex.split(self._apps[app]['current-command'])
            if argv:
                argv[0] = os.path.join(path, argv[0])
                try:
                    contents = subprocess.check_output(
                        argv, cwd=path,
                        stderr=subprocess.DEVNULL).decode("utf-8")
                except (subprocess.CalledProcessError, OSError):
                    contents = ""

        if contents == '':
            return current_version

        if isinstance(pattern, str):
            pattern = [pattern]

        for p in pattern:
            for match in re.finditer(p, contents):
                current_version.extend(match.groups())

        return [x for x in current_version if x is not None and x.strip() != ""]

    def get_latest_version(self, app):
        app = self._apps[app]
        pattern = re.compile(app['tag-regex'])

        versions = []

        tags = self._get_tags(app['url'])

        for tag in tags:
            match = re.match(app['tag-exclude'], tag, flags=re.IGNORECASE)
            if match is not None:
                continue
            match = pattern.match(tag)
            if match is not None:
                versions.append(match.groups())

        # Sort with a key that keeps segments type-comparable (tuples of
        # (rank, int, str)), preventing TypeError on mixed int/str
        # comparisons. Missing segments (None/"") sort as 0, non-numeric
        # segments (e.g. "pl") sort after any number.
        def sort_key(row):
            key = []
            for item in row:
                if item is None or item == "":
                    key.append((0, 0, ""))
                elif item.isdigit():
                    key.append((0, int(item), ""))
                else:
                    key.append((1, 0, item))
            return tuple(key)

        versions.sort(key=sort_key)

        if not versions:
            return []

        return [x for x in versions[-1] if x is not None and x != ""]

    def _get_tags(self, url):
        refs = self._lsremote_tags_cached(url)
        tags = []

        for r in refs:
            r = r.replace("refs/tags/", "")
            r = r.replace("^{}", "")

            if r not in tags:
                tags.append(r)

        return tags

    def _lsremote_tags_cached(self, url):
        key = hashlib.sha1(url.encode()).hexdigest()

        if not os.path.exists(self._cachedir):
            os.makedirs(self._cachedir)
        cachefile = os.path.join(self._cachedir, key)

        if os.path.isfile(cachefile):
            if os.path.getmtime(cachefile) > time.time() - self._cache_age:
                with open(cachefile, "r", encoding='utf8') as f:
                    data = f.read()
                    return json.loads(data)

        data = self._lsremote_tags(url)

        with open(cachefile, "w", encoding='utf8') as f:
            jdata = json.dumps(data)
            f.write(jdata)

        return data

    def _lsremote_tags(self, url):
        remote_refs = {}
        g = git.cmd.Git()
        for ref in g.ls_remote("--tags", url).split('\n'):
            if '\t' not in ref:
                continue
            hash_ref_list = ref.split('\t')
            remote_refs[hash_ref_list[1]] = hash_ref_list[0]
        return remote_refs


def main():
    # The same options must be accepted before and after the subcommand.
    # In the subparsers the defaults are SUPPRESS so a value given before
    # the command is not overwritten by the subparser default.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--cache-age", type=int, default=argparse.SUPPRESS, metavar="SECONDS",
        help="maximum age of cached tag lists (default: 3600)")
    common.add_argument(
        "--no-commands", action="store_true", default=argparse.SUPPRESS,
        help="never execute current-command binaries (recommended as root)")

    parser = argparse.ArgumentParser(
        prog="wauc",
        description="Check versions of installed web applications against "
                    "the latest upstream git tags.")
    parser.add_argument(
        "--cache-age", type=int, default=3600, metavar="SECONDS",
        help="maximum age of cached tag lists (default: 3600)")
    parser.add_argument(
        "--no-commands", action="store_true",
        help="never execute current-command binaries (recommended as root)")
    sub = parser.add_subparsers(dest="command", metavar="command")
    sub.add_parser("short", parents=[common],
                   help="one line per installation (default)")
    sub.add_parser("full", parents=[common],
                   help="detailed output per installation")
    sub.add_parser("json", parents=[common],
                   help="machine-readable JSON report "
                        "(exit code 1 if an installation is outdated)")
    sub.add_parser("test-prepare", aliases=["test_prepare"], parents=[common],
                   help="clone all app repositories into the test directory "
                        "and write installations-test.yml")
    sub.add_parser("test-run", aliases=["test_run"], parents=[common],
                   help="check versions of the test installations")
    parser.set_defaults(command="short")

    args = parser.parse_args()

    rootdir = os.path.dirname(os.path.realpath(__file__))
    rootdir = os.path.dirname(rootdir)
    myWauc = WebAppUpdateChecker(rootdir, cache_age=args.cache_age,
                                 allow_commands=not args.no_commands)
    sys.exit(myWauc.run(args.command.replace("_", "-")))


if __name__ == '__main__':
    main()