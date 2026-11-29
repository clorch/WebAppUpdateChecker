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


class WebAppUpdateChecker():
    def __init__(self, rootdir, cache_age=3600):
        self._apps = []
        self._testdir = os.path.join(rootdir, "test")
        self._configdir = os.path.join(rootdir, "config")
        self._cachedir = os.path.join(rootdir, "cache")
        self._cache_age = cache_age

    def run(self, command="short"):
        with open(os.path.join(self._configdir, "apps.yml"), 'r') as ymlfile:
            self._apps = yaml.safe_load(ymlfile)

        self._clean_cache()

        installations = os.path.join(self._configdir, "installations.yml")
        installations_test = os.path.join(self._configdir, "installations-test.yml")

        if command == "short":
            self.check_versions(installations, verbose=False)
        elif command == "full":
            self.check_versions(installations, verbose=True)
        elif command == "test-prepare":
            self.test_prepare()
        elif command == "test-run":
            self.check_versions(installations_test, verbose=True)
        else:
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

    def check_versions(self, configfile, verbose=True):
        try:
            with open(configfile, 'r') as ymlfile:
                installations = yaml.safe_load(ymlfile) or {}
        except yaml.YAMLError as err:
            msg = "invalid YAML in {:}: {:}".format(configfile, err)
            print(self._color(msg, "red"))
            return

        if not isinstance(installations, dict):
            msg = "invalid content in {:}: mapping expected".format(configfile)
            print(self._color(msg, "red"))
            return

        if not installations:
            msg = "no installations found in {:}".format(configfile)
            print(self._color(msg, "red"))
            return

        max_app_len = max(len(inst) for inst in installations)

        for inst in sorted(installations):
            entry = installations[inst] if isinstance(installations[inst], dict) else {}
            app = entry.get('app')
            path = entry.get('path')

            if verbose:
                print("=== " + inst + " ===")
                print(" App:     " + str(app))
                print(" Path:    " + str(path))
                print(" Version: ", end="")
            else:
                print(inst.ljust(max_app_len + 2), end="")

            if app not in self._apps:
                print(self._color("unknown app definition", "red"))
                if verbose:
                    print("")
                continue

            current = self.get_current_version(app, path)
            latest = self.get_latest_version(app)

            if not current:
                print(self._color("could not get current version", "red"))
            elif not latest:
                print(self._color("could not determine latest version", "red"))
            else:
                cv = self._format_version(current)
                lv = self._format_version(latest)
                compare = self._compare_versions(current, latest)
                if compare < 0:
                    line = "{:} < {:}".format(self._color(cv, "red"), lv)
                    print(line)
                elif compare == 0:
                    print(self._color(cv, "green"))
                else:
                    line = "{:} > {:}".format(self._color(cv, "yellow"), lv)
                    print(line)

            if verbose:
                print("")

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

        if contents == '' and 'current-command' in self._apps[app]:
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
    parser = argparse.ArgumentParser(
        prog="wauc",
        description="Check versions of installed web applications against "
                    "the latest upstream git tags.")
    parser.add_argument(
        "--cache-age", type=int, default=3600, metavar="SECONDS",
        help="maximum age of cached tag lists (default: 3600)")
    sub = parser.add_subparsers(dest="command", metavar="command")
    sub.add_parser("short",
                   help="one line per installation (default)")
    sub.add_parser("full",
                   help="detailed output per installation")
    sub.add_parser("test-prepare", aliases=["test_prepare"],
                   help="clone all app repositories into the test directory "
                        "and write installations-test.yml")
    sub.add_parser("test-run", aliases=["test_run"],
                   help="check versions of the test installations")
    parser.set_defaults(command="short")

    args = parser.parse_args()

    rootdir = os.path.dirname(os.path.realpath(__file__))
    rootdir = os.path.dirname(rootdir)
    myWauc = WebAppUpdateChecker(rootdir, cache_age=args.cache_age)
    myWauc.run(args.command.replace("_", "-"))


if __name__ == '__main__':
    main()