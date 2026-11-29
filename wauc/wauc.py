#!/usr/bin/env python3
import os
import time
import json
import re
import hashlib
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
        with open(configfile, 'r') as ymlfile:
            installations = yaml.safe_load(ymlfile)
            max_app_len = len(max(installations, key=len))

            for inst in sorted(installations):
                if verbose:
                    print("=== " + inst + " ===")
                    print(" App:     " + installations[inst]['app'])
                    print(" Path:    " + installations[inst]['path'])
                    print(" Version: ", end="")
                else:
                    print(inst.ljust(max_app_len + 2), end="")

                app = installations[inst]['app']
                path = installations[inst]['path']
                current = self.get_current_version(app, path)
                latest = self.get_latest_version(app)

                if len(current) > 0 and len(latest) > 0:
                    lv = self._format_version(latest)
                    compare = self._compare_versions(current, latest)
                    if compare < 0:
                        cv = colored(self._format_version(current), "red")
                        print("{:} < {:}".format(cv, lv))
                    elif compare == 0:
                        cv = colored(self._format_version(current), "green")
                        print("{:}".format(cv))
                    elif compare > 0:
                        cv = colored(self._format_version(current), "yellow")
                        print("{:} > {:}".format(cv, lv))

                if verbose:
                    print("")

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

        if len(v1) < len(v2):
            v1.append("0" * (len(v2) - len(v1)))

        if len(v2) < len(v1):
            v2.append("0" * (len(v1) - len(v2)))

        for i in range(0, min(len(v1), len(v2))):
            if (not v1[i].isdigit()) or not (v2[i].isdigit()):
                break
            if int(v1[i]) > int(v2[i]):
                return 1
            elif int(v1[i]) < int(v2[i]):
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

        if contents == '' and  'current-command' in self._apps[app]:
            pattern = self._apps[app]['current-command-regex']
            cmd = os.path.join(path, self._apps[app]['current-command'])
            contents = subprocess.check_output(cmd, shell=True).decode("utf-8")

        if contents == '':
            print(colored("could not get current version", "red"))
            return current_version

        if isinstance(pattern, str):
            pattern = [pattern]

        for p in pattern:
            re.compile(p)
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

        versions.sort(key=lambda row:
                      tuple(0 if item is None or item == "" else (
                            int(item) if item.isdigit() else item)
                            for item in row))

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