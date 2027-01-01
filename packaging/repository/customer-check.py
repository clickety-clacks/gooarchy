#!/usr/bin/env python3
"""Check A: every reference in the built packages and release notes must resolve for a customer.

  check   read a signed transfer and the release notes, write a private receipt
  verify  used by upload.sh: the receipt is clean and binds these exact bytes

The rules are described in README.md, "Customer check". Shipped programs are read, never run.
"""
from __future__ import annotations

import argparse
import fnmatch
import gzip
import hashlib
import ipaddress
import json
import posixpath
import re
import shlex
import socket
import subprocess
import sys
import tarfile
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

SCHEMA = "gooarchy-customer-check-v1"
NOTES = "release-notes"
COMPILED = " (usage text)"
HERE = Path(__file__).resolve().parent
ALLOWLIST = HERE / "customer-check-allowlist.json"

# Names that belong to this product family. Everything else is the base system's.
OWN = r"(?:gooarchy|scottland|agentd|attentiond|cua-driver|cua-cursor)"
OWN_NAME = re.compile(OWN + r"(?:[-_][a-z0-9]+)*")
RECORD = re.compile(r"(?<![A-Za-z0-9_])(?:wi|asg|att|art|dr|s)_[0-9a-f]{8}(?:-[0-9a-f]{4}){0,3}(?:-[0-9a-f]{12})?(?![A-Za-z0-9_])")
# SHA-256 of each internal machine name in lower case; the names stay out of this public file.
HOST_NAMES = {
    "2c8c4f00dee0bb25cb5cda2ef243456e7fa9a11dbb37a24b159d3c35177a0393",
    "34831eccb70007e3ed06bb8ba0e2c80e661c440d09fb6513c96cd1fdeb5c57cc",
    "425f582e5c8a6b5a980f2cfe36b5f057b8052c7ba70ff2c9802c8f5ccf2178af",
    "833dc869548f1c4cf789a9fed733def2aae92697070cb31066b883ea6f91d4aa",
    "8b3d8d8d557b66d3a2524117171e1ad4cb6affb18b29f5ef2196755736d649ef",
    "b6ff9914366deb5d4d4a43d7d44c85ec462977d28600694816168ff707ade897",
    "c0d93ea09e20eb4c5ca5b8f26dead01bd67c5599fadc8ceb44ba7e24d48722fc",
    "c6c2307ac025abfed680cb646bc38ca3c3d6e02662a0f2faa143dcff22268a49",
    "c9bc5884fe86a6255d97633cb65e61d4a73f7eca69206fdfdc692d5bc6c6ec67",
    "d2f447346a412ee95872a46a3e2fa1348d08af52ff6ab3edd4dc48ed30c8660a",
    "e5f3fb38acf855bcada5710aad0bb6ef29e18a4a71e646df138d4e0fa88c66c2",
    "fe05771a3d1c86c1f2849cb099d8f5377f65e461ba999dbacf8337cdd501743e",
}
URL = re.compile(r"""https?://(?:<[^>\s]+>|\$?\{[^}\s]*\}|[^\s<>`"'\\)\]|])+""")
OWN_PATH = re.compile(r"(?<![\w.~$}/*%-])/(?:usr|etc|opt)/[^\s`\"'()<>,;:=|&\\\]}$]*")
LINK = re.compile(r"\[[^\]\n]*\]\(([^\s)]+)\)")
FENCE = re.compile(r"^[ \t]*```[^\n]*\n(.*?)^[ \t]*```[ \t]*$", re.M | re.S)
SPAN = re.compile(r"(?<!`)`([^`]+)`(?!`)")
FLAG = re.compile(r"(?<![\w-])--[a-z][a-z0-9-]*")
NAMED = re.compile(r"\b(skill|role|rule|bundle)\s+[`\"]([a-z][a-z0-9-]*)[`\"]|[`\"]([a-z][a-z0-9-]*)[`\"]\s+(skill|role|rule|bundle)\b")
PLACEHOLDER = re.compile(r"<[^>]*>|\$|\{[^}]*\}|%[a-zA-Z](?![0-9A-Fa-f])|\.\.\.|…|\bNAME\b")
DOC_FILE = re.compile(r"(?:[\w.@+-]+/)*[\w.@+-]+\.(?:md|txt|sh|py|qml|js|json|toml|patch)|(?:[\w.@+-]+/)+|(?:\./|\.\./)[\w./@+-]+")
RUN = re.compile(r"\b(?:[Rr]un|[Tt]ry|[Uu]se)\s+`?((?:(?:sudo|env|exec|\w+=\S*)\s+)*" + OWN + r"[a-z0-9_-]*(?:\s+(?:-[a-z]\b|--[a-z][a-z0-9-]*|[a-z][a-z-]*))*)")
DOC = re.compile(r"\.(?:md|txt|\d\.gz)$|(?:^|/)(?:README|NOTICE)[^/]*$|^" + NOTES + "$")
# Files that are program code: only what they say to a reader is checked for paths and commands.
CODE = re.compile(r"\.(?:qml|js|py|sh|h)$")
BLOCK = (r"""^[ \t]*(?:#|//|/?\*)[^\n]*$|<<-?[ ]*['"]?(?P<end>\w+)['"]?[^\n]*\n.*?^\s*(?P=end)$"""
         r"""|\"{3}.*?\"{3}""")
SAID_BLOCK = re.compile(BLOCK, re.M | re.S)
MESSAGE = re.compile(r"\b(?:echo|printf|print|die|fail|warn|error|raise|help)\b|(?:^|\s)(?:#|//)\s")
SAID = re.compile(BLOCK + r"|^[^\n]*(?:" + MESSAGE.pattern + r")[^\n]*$", re.M | re.S)
# What makes an address one the program requests, and what may stand before a command.
REQUEST = re.compile(r"\b(?:curl|wget|urlopen|Request|fetch|XMLHttpRequest|requests\.\w+|\w+\.open)\b")
PREFIX = {"sudo", "env", "exec"}
# Skills the base system provides: Omarchy, which scottland-omarchy is installed on, ships its own.
BASE_SKILLS = {"omarchy"}
# The third-party program that the cua-driver wrapper runs.
UPSTREAM = "usr/lib/cua-driver/cua-driver-upstream"
TEXT_RUN = re.compile(rb"[\t\n\x20-\x7e\x80-\xff]{20,}")


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def skip_reason(name: str) -> str | None:
    """Files no customer reads as this product's text."""
    if name in (".BUILDINFO", ".MTREE"):
        return "package build metadata, not installed"
    if "/node_modules/" in name:
        return "third-party library code"
    if name.startswith("usr/lib/modules/"):
        return "kernel build tree"
    if name.startswith("usr/share/licenses/") and not re.fullmatch(r"usr/share/licenses/[^/]+/[^/]+", name):
        return "third-party licence text"
    if re.search(r"\.(?:so[.\d]*|node)$", name):
        return "shared library"
    if name == UPSTREAM:
        return "third-party program behind a shipped wrapper"
    return None


class Transfer:
    """What the archives provide, and the text in them."""

    def __init__(self) -> None:
        self.paths: set[str] = set()          # absolute paths, files and directories
        self.owned: dict[str, set[str]] = {}  # the same, by package
        self.links: dict[str, str] = {}       # absolute symlink path -> absolute target
        self.programs: dict[str, bytes] = {}  # absolute path -> contents
        self.texts: dict[tuple[str, str], str] = {}
        self.surfaces: list[dict[str, str]] = []  # files read, with the digest of their bytes
        self.skipped: list[dict[str, str]] = []
        self.packages: set[str] = set()
        self.skills: set[str] = set()

    def provide(self, package: str, path: str) -> None:
        # Installing a package links its tools/base programs into /usr/bin.
        if "/tools/base/" in path:
            self.provide(package, "/usr/bin/" + posixpath.basename(path))
        while path not in ("/", ""):
            self.paths.add(path)
            if "/node_modules/" not in path and not path.startswith("/usr/lib/modules/"):
                self.owned.setdefault(package, set()).add(path)
            path = posixpath.dirname(path)

    def add_archive(self, package: str, path: Path) -> None:
        self.packages.add(package)
        with path.open("rb") as stream:
            compressed = stream.read(4) == b"\x28\xb5\x2f\xfd"
        if not compressed:
            with tarfile.open(path) as archive:
                self.read(package, archive)
            return
        with subprocess.Popen(["zstd", "-dcq", "--", str(path)], stdout=subprocess.PIPE) as process:
            with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
                self.read(package, archive)
            process.stdout.read()
        if process.returncode:
            raise ValueError(f"could not decompress {path.name}")

    def read(self, package: str, archive: tarfile.TarFile) -> None:
        for member in archive:
            name = member.name.removeprefix("./")
            absolute = "/" + name
            if not name.startswith("."):
                self.provide(package, absolute)
            if member.issym():
                target = posixpath.normpath(posixpath.join(posixpath.dirname(absolute), member.linkname))
                self.links[absolute] = target
                # A shipped link's target is a path the product itself fills in.
                self.provide(package, target)
            if not member.isfile():
                continue
            reason = skip_reason(name)
            if name == UPSTREAM:
                self.programs[absolute] = archive.extractfile(member).read()
            if reason:
                # One row per directory keeps the kernel and node_modules trees readable.
                row = {"package": package, "file": re.sub(r"(node_modules|modules)/.*", r"\1/", name), "reason": reason}
                if row not in self.skipped[-1:]:
                    self.skipped.append(row)
                continue
            data = archive.extractfile(member).read()
            surface = {"package": package, "path": name, "sha256": hashlib.sha256(data).hexdigest()}
            if name.endswith(".gz") and name.startswith("usr/share/man/"):
                data = gzip.decompress(data)
            if member.mode & 0o111:
                self.programs[absolute] = data
            if data[:4] == b"\x7fELF":
                usage = usage_text(data)
                if usage:
                    self.texts[package, name + COMPILED] = usage
                    self.surfaces.append({**surface, "read": "usage text"})
                else:
                    self.skipped.append({"package": package, "file": name, "reason": "compiled program without usage text"})
                continue
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                text = "\0"
            if "\0" in text:
                self.skipped.append({"package": package, "file": name, "reason": "not text"})
                continue
            if name == ".PKGINFO":
                text = "\n".join(line for line in text.splitlines() if re.match(r"(pkgdesc|url|optdepend) =", line))
            if posixpath.basename(name) == "SKILL.md":
                self.skills.add(posixpath.basename(posixpath.dirname(name)))
            self.texts[package, name] = text
            self.surfaces.append({**surface, "read": "pkgdesc, url, optdepend"} if name == ".PKGINFO" else surface)

    def command(self, name: str) -> str | None:
        """Path of a shipped command: on PATH, or a tool its front command dispatches to."""
        found = sorted((p for p in {*self.programs, *self.links} if posixpath.basename(p) == name),
                       key=lambda p: not p.startswith("/usr/bin/"))
        return found[0] if found else None

    def help(self, path: str) -> str:
        """Everything a shipped command says about its own arguments."""
        for _ in range(5):
            if path in self.links:
                path = self.links[path]
        data = self.programs.get(path)
        if data is None:  # A link filled in at install: read the shipped tool of that name.
            data = next((d for p, d in self.programs.items() if posixpath.basename(p) == posixpath.basename(path)), b"")
        if data[:4] == b"\x7fELF":
            return usage_text(data) or data.decode("utf-8", "replace")
        text = data.decode("utf-8", "replace")
        if re.search(r"^\s*exec ", text, re.M):  # A wrapper also takes what it passes on.
            text += "".join(d.decode("utf-8", "replace") for p, d in self.programs.items()
                            if d is not data and re.search(r"(?<![\w-])" + re.escape(posixpath.basename(p)) + r"(?![\w-])", text))
        return text


def usage_text(data: bytes) -> str:
    runs = [run for run in TEXT_RUN.findall(data) if re.search(rb"[Uu]sage:|USAGE", run)]
    return "\n".join(run.decode("utf-8", "replace") for run in runs)


class Checker:
    def __init__(self, transfer: Transfer) -> None:
        self.transfer = transfer
        self.findings: list[dict[str, str]] = []
        self.errors: list[str] = []
        self.urls: dict[tuple[str, bool], list[tuple[str, str]]] = {}
        # Names in the home-directory paths each package gives for itself.
        self.runtime_names: dict[str, set[str]] = {}
        for (package, _), text in transfer.texts.items():
            for path in re.findall(r"(?:~|\$\{?XDG_\w+[^/\s`]*|\$HOME)/[^\s`\"'()]+", text):
                self.runtime_names.setdefault(package, set()).update(part for part in path.split("/")[1:] if part)

    def find(self, where: tuple[str, str], quote: str, reason: str) -> None:
        row = {"package": where[0], "file": where[1], "quote": quote, "reason": reason}
        if row not in self.findings:
            self.findings.append(row)

    def run(self) -> None:
        for where, text in self.transfer.texts.items():
            self.check_text(where, text)
        with ThreadPoolExecutor(16) as pool:
            for ((url, _), places), reason in zip(self.urls.items(), pool.map(self.fetch, self.urls)):
                for where in places if reason else ():
                    self.find(where, url, reason)

    def check_text(self, where: tuple[str, str], text: str) -> None:
        for match in RECORD.finditer(text):
            self.find(where, match.group(), "internal record identifier")
        # Quoted by digest, so that neither the receipt nor an allowlist entry spells the name.
        for word in sorted({word.lower() for word in re.findall(r"[A-Za-z]+", text)}):
            name = hashlib.sha256(word.encode()).hexdigest()
            if name in HOST_NAMES:
                self.find(where, name, "internal machine name, quoted as its SHA-256")
        code = not DOC.search(where[1]) and bool(CODE.search(where[1]) or text.startswith("#!"))
        # XML document types and namespaces are identifiers, not links.
        linked = re.sub(r"<!DOCTYPE[^>]*>|xmlns[:\w]*=\S+", "", text)
        said = [match.span() for match in SAID_BLOCK.finditer(linked)] if code else []
        for match in URL.finditer(linked):
            url = match.group().rstrip(".,;:*")
            request = code and not any(a <= match.start() < b for a, b in said) and self.is_request(linked, match.start())
            self.check_url(where, self.requested(linked, url) if request else url, request)
        for match in RUN.finditer(text):
            self.check_command(where, match[1].split(), prose=True)
        if code:
            text = "\n".join(match.group() for match in SAID.finditer(text))
        for match in OWN_PATH.finditer(text):
            path = match.group().rstrip(".,")
            # A compiler runs the next string into the last one, so a provided path may carry on in letters.
            if where[1].endswith(COMPILED) and any(
                    path.startswith(p) and path[len(p):][:1].isalpha() for p in self.transfer.paths):
                continue
            self.check_absolute(where, path)
        for before, first, second, after in NAMED.findall(text):
            kind, name = before or after, first or second
            if not (kind == "skill" and name in self.transfer.skills | BASE_SKILLS):
                self.find(where, name, f"no {kind} of this name is in the packages")
        if DOC.search(where[1]):
            prose = FENCE.sub("", text)
            for target in LINK.findall(prose):
                if not re.match(r"[a-z]+:|#", target):
                    self.check_relative(where, target.split("#")[0])
            # A link's label is not itself a path when the link already leads to the web.
            for span in SPAN.findall(re.sub(r"\[[^\]]*\]\(https?:[^)]*\)", "", prose)):
                self.check_code(where, " ".join(span.split()), span=True)
            for fence in FENCE.findall(text):
                for line in fence.replace("\\\n", " ").splitlines():
                    self.check_code(where, line.strip().removeprefix("$ "))
            return
        for line in text.splitlines():
            if where[1].endswith(".desktop") and line.startswith("Exec="):
                self.check_code(where, line.removeprefix("Exec="))
            else:
                for span in SPAN.findall(line):
                    self.check_code(where, span, span=True)

    def is_request(self, text: str, start: int) -> bool:
        """Whether the program itself asks for this address, rather than showing it to a reader."""
        line = text[text.rfind("\n", 0, start) + 1:].split("\n", 1)[0]
        before = text[text.rfind("\n", 0, start) + 1:start]
        if MESSAGE.search(before):
            return False
        if REQUEST.search(line):
            return True
        name = re.search(r"(\w+)\s*[=:]\s*[\"'`]?$", before)
        return bool(name) and any(REQUEST.search(row) and re.search(r"\b" + name[1] + r"\b", row)
                                  for row in text.splitlines())

    def requested(self, text: str, url: str) -> str:
        """The address a program requests: a base it keeps in a variable, plus the file it asks for."""
        if url.endswith("?"):
            return "$"  # Needs the query the program adds.
        name = re.search(r"(\w+)=[\"']?" + re.escape(url) + r"[\"']?$", text, re.M)
        suffix = re.search(r"\$\{?" + name[1] + r"\}?(/[^\s\"']+)", text) if name else None
        return url + suffix[1] if suffix else url

    def check_url(self, where: tuple[str, str], url: str, request: bool = False) -> None:
        if PLACEHOLDER.search(url):
            return
        host = urlsplit(url).hostname or ""
        if re.search(r"(?:^|\.)(?:example(?:\.(?:com|org|net))?|invalid|test)$", host) or not host:
            return
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if host == "localhost" or address is not None and address.is_loopback:
            return  # The customer's own machine.
        if address is not None and not address.is_global:
            self.find(where, url, "address is on a private network")
            return
        self.urls.setdefault((url, request), []).append(where)

    def fetch(self, link: tuple[str, bool]) -> str | None:
        url, request = link
        try:
            addresses = {row[4][0] for row in socket.getaddrinfo(urlsplit(url).hostname, None)}
        except OSError as error:
            return f"does not resolve on the public web: {error}"
        if not all(ipaddress.ip_address(address).is_global for address in addresses):
            return "host is on a private network"
        reason = ""
        for _ in range(2):
            try:
                page = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (customer-check)"})
                with urllib.request.urlopen(page, timeout=30) as response:
                    if re.search(r"/(?:login|signin|sign-in)(?:[/?]|$)", response.geturl()):
                        return "page needs a sign-in"
                    return None
            except urllib.error.HTTPError as error:
                if request and error.code in (400, 403, 405, 429):
                    return None  # A public service that answers the program's own request, not this one.
                reason = f"does not resolve on the public web: HTTP {error.code}"
            except (OSError, ValueError) as error:
                reason = f"does not resolve on the public web: {error}"
        return reason

    def check_absolute(self, where: tuple[str, str], path: str) -> None:
        if not re.search(r"/" + OWN, path) or PLACEHOLDER.search(path):
            return
        path = path.rstrip("/")
        if path in self.transfer.paths or "*" in path and fnmatch.filter(self.transfer.paths, path):
            return
        self.find(where, path, "no package in this transfer provides this path")

    def check_relative(self, where: tuple[str, str], path: str) -> None:
        clean = posixpath.normpath(path)
        if PLACEHOLDER.search(path) or clean == ".":
            return
        beside = posixpath.normpath(posixpath.join("/", posixpath.dirname(where[1]), clean))
        suffix = "/" + clean.replace("../", "")
        if beside in self.transfer.paths or any(p.endswith(suffix) for p in self.transfer.owned.get(where[0], ())):
            return
        if clean in self.runtime_names.get(where[0], ()):
            return
        self.find(where, path, "no package in this transfer provides this path")

    def check_code(self, where: tuple[str, str], code: str, span: bool = False) -> None:
        if span and DOC_FILE.fullmatch(code):
            self.check_relative(where, code)
            return
        try:
            words = shlex.split(code, comments=True)
        except ValueError:
            words = code.split()
        words = self.unprefixed(words)
        if not words:
            return
        script = words[1] if words[0] in ("python3", "bash", "sh", "node") and len(words) > 1 else words[0]
        if DOC_FILE.fullmatch(script):
            self.check_relative(where, script)
        if words[0] == "make" and len(words) > 1:
            if not any(p.endswith("/Makefile") for p in self.transfer.owned.get(where[0], ())):
                self.find(where, code, "no Makefile is in the packages")
        # Every own command in the line, each with the words up to the next separator.
        for part in re.split(r"[|;&]+|(?<=\s)--(?=\s)|\$\(", code):
            self.check_command(where, part.split())

    def unprefixed(self, words: list[str]) -> list[str]:
        """The command itself, without sudo, env, exec and variable assignments in front."""
        words = list(words)
        while words and (words[0] in PREFIX or re.match(r"\w+=", words[0])):
            if words.pop(0) in PREFIX:
                while words and words[0].startswith("-"):
                    if words.pop(0) in ("-u", "-g", "-a", "-C"):  # These take a value.
                        words[:1] = []
        return words

    def check_command(self, where: tuple[str, str], words: list[str], prose: bool = False) -> None:
        quote = " ".join(words)
        words = self.unprefixed(words)
        if not words or not OWN_NAME.fullmatch(words[0]):
            return
        name, arguments = words[0], words[1:]
        transfer = self.transfer
        if not transfer.command(name):
            known = name in transfer.packages or name in transfer.skills or any(
                posixpath.basename(p).split(".")[0] == name for p in transfer.paths)
            if not known or arguments and not prose:
                self.find(where, quote, f"{name} is not in the packages")
            return
        if name in ("gooarchy", "scottland") and arguments and re.fullmatch(r"[a-z][a-z-]*", arguments[0]):
            if arguments[0] != "help":
                name = f"{name}-{arguments.pop(0)}"
                if not transfer.command(name):
                    if not prose:  # "Run gooarchy to start" names no tool.
                        self.find(where, quote, f"{name} is not in the packages")
                    return
        text = transfer.help(transfer.command(name))
        wanted = [f for f in FLAG.findall(" ".join(arguments)) if f not in ("--help", "--version")]
        if arguments and not prose and re.fullmatch(r"[a-z][a-z-]*", arguments[0]):
            wanted.append(arguments[0])
        for word in wanted:
            if not re.search(r"(?<![\w-])" + re.escape(word) + r"(?![\w-])", text):
                self.find(where, quote, f"{name} does not offer {word}")


def protocol(bundle: Path, manifest_sha256: str) -> dict:
    """The manifest, after the repository protocol has verified the transfer's bytes."""
    subprocess.run([sys.executable, str(HERE / "repository-protocol.py"), "verify-signed", "--bundle", str(bundle),
                    "--expected-manifest-sha256", manifest_sha256], check=True, stdout=subprocess.DEVNULL)
    return json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))


def identity(manifest: dict, bundle: Path, notes: Path) -> dict:
    """What a receipt is bound to. upload.sh recomputes this from its own copy."""
    commit = subprocess.run(["git", "-C", str(HERE), "rev-parse", "HEAD"], check=True, capture_output=True, text=True)
    return {
        "schema": SCHEMA,
        "release": {
            "manifest_sha256": sha256(bundle / "manifest.json"),
            "source_commit": manifest["source_commit"],
            "source_tree": manifest["source_tree"],
        },
        "checker": {"commit": commit.stdout.strip(), "sha256": sha256(Path(__file__).resolve())},
        "archives": [{"filename": p["filename"], "package": p["name"], "version": p["version"],
                      "sha256": sha256(bundle / "payload" / p["filename"])} for p in manifest["packages"]],
        "publication": {"release_notes_sha256": sha256(notes)},
    }


def open_findings(receipt: dict) -> list[tuple[str, dict]]:
    """Findings without an entry in the allowlist, which only the product owner adds to."""
    entries = json.loads(ALLOWLIST.read_text(encoding="utf-8"))["entries"]
    allowed = {(e["package"], e["file"], e["quote"]) for e in entries if e["reason"] and e["approved_by"]}
    found = [(archive["package"], row) for archive in receipt["archives"] for row in archive["findings"]]
    found += [(NOTES, row) for row in receipt["publication"]["findings"]]
    return [(package, row) for package, row in found if (package, row["file"], row["quote"]) not in allowed]


def inspect(bound: dict, payload: Path, notes: Path) -> dict:
    """The receipt: the identity it is bound to, with what was read and found."""
    transfer = Transfer()
    errors = []
    for archive in bound["archives"]:
        try:
            transfer.add_archive(archive["package"], payload / archive["filename"])
        except (OSError, ValueError, EOFError, tarfile.TarError) as error:
            errors.append(f"{archive['filename']}: {error}")
    transfer.texts[NOTES, NOTES] = notes.read_text(encoding="utf-8")
    checker = Checker(transfer)
    checker.run()

    def rows(table: list[dict], package: str) -> list[dict]:
        return [{k: v for k, v in row.items() if k != "package"} for row in table if row["package"] == package]

    receipt = {
        **bound,
        "archives": [{**archive, "surfaces": rows(transfer.surfaces, archive["package"]),
                      "skipped": rows(transfer.skipped, archive["package"]),
                      "findings": rows(checker.findings, archive["package"])} for archive in bound["archives"]],
        "resolution": {
            "packages": [{"name": a["package"], "version": a["version"]} for a in bound["archives"]],
            "urls": sorted({url for url, _ in checker.urls}),
        },
        "publication": {**bound["publication"], "findings": rows(checker.findings, NOTES)},
        "errors": errors,
    }
    receipt["result"] = "fail" if errors or open_findings(receipt) else "pass"
    return receipt


def verify(receipt: dict, bound: dict) -> None:
    def same(name: str, theirs: object, ours: object) -> None:
        if theirs != ours:
            raise ValueError(f"the receipt is for a different {name}")

    same("schema", receipt["schema"], bound["schema"])
    for section in ("release", "checker"):
        for key, value in bound[section].items():
            same(f"{section} {key}", receipt[section][key], value)
    keys = ("filename", "package", "version", "sha256")
    same("archive set", [{k: a[k] for k in keys} for a in receipt["archives"]], bound["archives"])
    same("release_notes_sha256", receipt["publication"]["release_notes_sha256"],
         bound["publication"]["release_notes_sha256"])
    if receipt["result"] != "pass" or receipt["errors"] or open_findings(receipt):
        raise ValueError("the receipt is not clean")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("check", "verify"))
    parser.add_argument("--signed-bundle", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--release-notes", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args()
    try:
        manifest = protocol(args.signed_bundle, args.manifest_sha256)
        bound = identity(manifest, args.signed_bundle, args.release_notes)
        if args.command == "verify":
            verify(json.loads(args.receipt.read_text(encoding="utf-8")), bound)
            return 0
        receipt = inspect(bound, args.signed_bundle / "payload", args.release_notes)
        args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        print(f"customer-check: {error}", file=sys.stderr)
        return 1
    for package, row in open_findings(receipt):
        print(f"{package}: {row['file']}: {row['quote']}: {row['reason']}")
    for error in receipt["errors"]:
        print(f"error: {error}")
    print(f"Customer check: {receipt['result']}")
    return 0 if receipt["result"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
